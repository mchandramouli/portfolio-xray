"""Engine skeleton (task 3.15). The framework's test client; no real port except where the
test is about the port itself. Offline."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portfolio_xray.accounts import FixedSalt
from portfolio_xray.engine import server
from portfolio_xray.engine.app import CLIENT_HEADER, create_app
from portfolio_xray.engine.client import EngineClient, EngineError, EngineUnreachable
from portfolio_xray.engine.context import build_context
from portfolio_xray.engine.db import EngineDb, GuardedConnection, WriteLock
from portfolio_xray.paths import INBOX_ENV, DataPaths

RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
CONTACT = "Test Person person@example.invalid"
H = {CLIENT_HEADER: "test"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def offline_ctx(paths, repo):
    from engine_helpers import NoNetwork

    return build_context(
        paths, repo, FixedSalt("s"), RECORDED.get, http=NoNetwork(paths.root / ".n")
    )


def make(tmp_path, **kw):
    paths = DataPaths.for_root(tmp_path / "data")
    return paths, create_app(paths, offline_ctx, **kw)


@pytest.fixture
def client(tmp_path):
    paths, app = make(tmp_path)
    with TestClient(app, headers=H, base_url="http://127.0.0.1:8502") as c:
        c.paths = paths
        yield c


def test_health_and_state(client):
    assert client.get("/health").json() == {"ok": True, "ready": True}
    s = client.get("/state").json()
    assert s["contact_set"] is False and s["openfigi_key_set"] is False
    assert s["counts"] == {
        "accounts": 0,
        "current_snapshots": 0,
        "current_positions": 0,
        "open_review_items": 0,
    }
    assert s["inbox"].endswith("inbox")


def test_a_request_without_the_client_header_gets_403(tmp_path):
    paths, app = make(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8502") as c:  # no default header
        for path in ("/health", "/state"):
            r = c.get(path)
            assert r.status_code == 403 and "not allowed" in r.json()["error"]


def test_a_request_with_another_host_gets_403(client):
    for host in ("evil.example", "127.0.0.1.evil.example", "attacker.test:8502"):
        r = client.get("/health", headers={**H, "Host": host})
        assert r.status_code == 403, host
    assert client.get("/health", headers={**H, "Host": "testserver"}).status_code == 403
    assert client.get("/health", headers={**H, "Host": "127.0.0.1:8502"}).status_code == 200
    assert client.get("/health", headers={**H, "Host": "localhost"}).status_code == 200


def test_state_returns_no_contact_and_no_key_only_whether_they_are_set(tmp_path):
    from portfolio_xray import settings

    paths, app = make(tmp_path)
    with TestClient(app, headers=H, base_url="http://127.0.0.1:8502") as c:
        settings.save_sec_contact(paths, CONTACT)
        settings.save_openfigi_key(paths, "abcd-1234-efgh")
        body = c.get("/state").text
        s = c.get("/state").json()
    assert s["contact_set"] is True and s["openfigi_key_set"] is True
    for secret in (CONTACT, "example.invalid", "person@", "abcd-1234-efgh"):
        assert secret not in body


def test_startup_clears_a_running_row_and_a_building_snapshot(tmp_path):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    db = EngineDb(paths.db)
    with db.write() as repo:
        repo.conn.execute(
            "INSERT INTO accounts (account_key, institution, label, authoritative_source) "
            "VALUES ('k','x','X','x')"
        )
        rid = repo.start_sync_run()
        repo.insert_snapshot("k", "2026-01-01", "file", "x", "building", True)
        repo.insert_snapshot("k", "2025-12-01", "file", "x", "active", True)
    db.close()
    app = create_app(paths, offline_ctx)
    with TestClient(app, headers=H, base_url="http://127.0.0.1:8502") as c:
        assert c.get("/state").json()["recovered"] == {"runs": 1, "building": 1}
    c2 = sqlite3.connect(paths.db)
    assert (
        c2.execute("SELECT status FROM sync_runs WHERE run_id=?", (rid,)).fetchone()[0]
        == "interrupted"
    )
    assert [r[0] for r in c2.execute("SELECT status FROM snapshots")] == ["active"]


def test_startup_seeds_the_bundle_into_an_empty_database(tmp_path, monkeypatch):
    from portfolio_xray.bundle import DEFAULT_PATH

    monkeypatch.setenv("PORTFOLIO_BUNDLE", str(DEFAULT_PATH))
    paths, app = make(tmp_path)
    with TestClient(app, headers=H, base_url="http://127.0.0.1:8502"):
        pass
    assert (
        sqlite3.connect(paths.db).execute("SELECT COUNT(*) FROM fund_filings").fetchone()[0] == 70
    )


def test_startup_makes_the_data_folder_owner_only(tmp_path):
    import os
    import stat

    old = os.umask(0o022)
    try:
        paths, app = make(tmp_path)
        with TestClient(app, headers=H, base_url="http://127.0.0.1:8502"):
            pass
    finally:
        os.umask(old)
    assert stat.S_IMODE(paths.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.db.stat().st_mode) == 0o600


# --- the port is the single-instance guard -------------------------------------------------
def test_a_second_engine_on_the_same_port_refuses_and_never_opens_the_database(tmp_path):
    first = server.bind(0)
    port = first.getsockname()[1]
    try:
        paths = DataPaths.for_root(tmp_path / "second")
        code = server.serve(paths, offline_ctx, port=port)
        assert code == 3
        assert not paths.db.exists()  # refused before the database was touched
        assert not paths.root.exists() or not any(paths.root.glob("portfolio.db*"))
    finally:
        first.close()


def test_bind_takes_the_port_and_a_second_bind_fails():
    s = server.bind(0)
    try:
        with pytest.raises(server.PortInUse):
            server.bind(s.getsockname()[1])
    finally:
        s.close()


def test_a_port_is_free_again_at_once_after_an_engine_that_served_connections_stopped():
    """Commands start and stop an engine one after another; TIME_WAIT must not block the next."""
    import socket

    first = server.bind(0)
    port = first.getsockname()[1]
    c = socket.create_connection(("127.0.0.1", port))
    a, _ = first.accept()
    a.sendall(b"x")
    a.close()  # the server side closes first: its end of the connection goes to TIME_WAIT
    c.recv(1)
    c.close()
    first.close()
    again = server.bind(port)  # must succeed immediately
    try:
        with pytest.raises(server.PortInUse):
            server.bind(port)  # and a live listener still refuses a second engine
    finally:
        again.close()


def test_the_engine_listens_on_loopback_only():
    s = server.bind(0)
    try:
        assert s.getsockname()[0] == "127.0.0.1"
    finally:
        s.close()


# --- the client ----------------------------------------------------------------------------
def test_the_client_sends_the_header_and_reads_errors_as_plain_sentences(tmp_path):
    paths, app = make(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8502") as raw:
        c = EngineClient("http://testserver", http=raw)
        raw.headers[CLIENT_HEADER] = "portfolio-xray"
        assert c.health()["ok"] is True and c.is_up()
        with pytest.raises(EngineError) as e:
            c.get("/no/such/path")
        assert e.value.status == 404


def test_the_client_says_so_when_no_engine_answers():
    c = EngineClient("http://127.0.0.1:1", timeout=0.5)
    assert c.is_up() is False
    with pytest.raises(EngineUnreachable):
        c.state()


# --- the write lock ------------------------------------------------------------------------
def test_write_transactions_never_overlap(tmp_path):
    import threading
    import time

    db = EngineDb(tmp_path / "w.db")
    with db.write() as repo:
        repo.conn.execute("CREATE TABLE IF NOT EXISTS t (n INTEGER)")
    inside, worst = [0], [0]
    guard = threading.Lock()

    def work():
        for _ in range(20):
            with db.write() as repo:
                with guard:
                    inside[0] += 1
                    worst[0] = max(worst[0], inside[0])
                repo.conn.execute("INSERT INTO t VALUES (1)")
                time.sleep(0.001)
                with guard:
                    inside[0] -= 1

    ts = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert worst[0] == 1
    assert db.reader().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 120
    db.close()


def test_the_lock_is_fair_and_reentrant():
    import threading

    lock = WriteLock()
    assert lock.acquire() and lock.acquire()  # reentrant for its owner
    order = []

    def waiter(n):
        lock.acquire()
        order.append(n)
        lock.release()

    ts = []
    for n in range(4):
        t = threading.Thread(target=waiter, args=(n,))
        t.start()
        ts.append(t)
        import time

        time.sleep(0.05)  # queue them in order
    lock.release()
    lock.release()
    [t.join() for t in ts]
    assert order == [0, 1, 2, 3]


def test_a_plain_statement_by_repo_code_takes_the_lock_until_commit(tmp_path):
    import threading

    db = EngineDb(tmp_path / "g.db")
    db.conn.execute("CREATE TABLE t (n INTEGER)")
    db.conn.commit()
    db.conn.execute("INSERT INTO t VALUES (1)")  # code written for a plain connection
    assert db.lock.held_by_me()
    got = []
    t = threading.Thread(target=lambda: (db.lock.acquire(), got.append(1), db.lock.release()))
    t.start()
    t.join(0.2)
    assert got == []  # another writer waits
    db.conn.commit()
    t.join(2)
    assert got == [1] and not db.lock.held_by_me()
    db.close()


def test_a_commit_by_a_thread_that_does_not_hold_the_lock_ends_nobody_elses_transaction(tmp_path):
    import threading

    db = EngineDb(tmp_path / "c.db")
    db.conn.execute("CREATE TABLE t (n INTEGER)")
    db.conn.commit()
    db.conn.execute("INSERT INTO t VALUES (1)")  # this thread has a transaction open
    t = threading.Thread(target=db.conn.commit)  # another thread's stray commit
    t.start()
    t.join()
    assert db.conn.in_transaction  # still open: the stray commit did nothing
    db.conn.rollback()
    assert db.reader().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    db.close()


def test_reads_do_not_wait_for_a_write_in_progress_and_see_only_committed_rows(tmp_path):
    db = EngineDb(tmp_path / "r.db")
    db.conn.execute("CREATE TABLE t (n INTEGER)")
    db.conn.commit()
    db.conn.execute("INSERT INTO t VALUES (1)")  # open, uncommitted
    assert db.reader().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    db.conn.commit()
    assert db.reader().execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    db.close()


def test_the_reader_connection_cannot_write(tmp_path):
    db = EngineDb(tmp_path / "ro.db")
    with pytest.raises(sqlite3.OperationalError):
        db.reader().execute("CREATE TABLE x (a)")
    db.close()


_ = (GuardedConnection, shutil)


def test_the_client_round_trips_names_with_odd_characters_through_save_and_delete(tmp_path):
    paths, app = make(tmp_path)
    names = ["50% bonds?", "a#b", "ira & roth", "x y"]
    with TestClient(app, base_url="http://127.0.0.1:8502") as raw:
        c = EngineClient("http://testserver", http=raw)
        raw.headers[CLIENT_HEADER] = "portfolio-xray"
        for n in names:
            c.post("/saved-filters", {"name": n, "accounts": [], "account_types": [],
                                      "institutions": ["fidelity"]})  # fmt: skip
        from portfolio_xray import saved_filters

        def in_file() -> list[str]:  # no account is open here, so none is listed (4.6)
            return sorted(f["name"] for f in saved_filters.load(paths.filters_file))

        assert c.get("/saved-filters") == [] and in_file() == sorted(names)
        left = list(names)
        for n in names:
            c.delete_saved_filter(n)
            left.remove(n)
            assert in_file() == sorted(left)
        with pytest.raises(EngineError):
            c.delete_saved_filter("50% bonds?")  # gone: a sentence, not a cut name
