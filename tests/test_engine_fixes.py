"""3c-1 review fixes (task 3.19b). In-process engine, offline."""

import sqlite3
import threading
import time

import pytest

from engine_helpers import (
    FID,
    HEADERS,
    LOOPBACK,
    WFR,
    Pace,
    drop,
    engine_client,
    pace_context,
    wait_done,
)
from portfolio_xray.paths import INBOX_ENV

HDR = "institution,account,account_name,account_type,symbol,description,security_type,"
HDR += "market_value,as_of\n"
CONTACT = "Test Person person@example.invalid"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def statement(paths, name, date, mystery=2000):
    rows = (
        f"Acme,A-1,Main,taxable,AAA,Alpha Corp,STOCK,5000.00,{date}\n"
        f"Acme,A-1,Main,taxable,,Mystery Fund,MUTUAL_FUND,{mystery}.00,{date}\n"
    )
    paths.inbox.mkdir(parents=True, exist_ok=True)
    (paths.inbox / name).write_text(HDR + rows)


def finish(c):
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


# (1) every run starts from the settings on disk ------------------------------------------------
def test_a_classification_saved_through_the_api_is_kept_by_a_later_statement_with_no_restart(
    tmp_path,
):
    c = engine_client(tmp_path)
    try:
        statement(c.paths, "a.csv", "2026-11-20")
        c.post("/sync")
        assert wait_done(c)["status"] == "done"
        before = [u for u in c.get("/unclassified").json() if u["description"] == "Mystery Fund"]
        assert before, "the fund starts Unclassified"
        r = c.post(
            "/classify",
            json={"description": "Mystery Fund", "proxy": "DGRO", "status": "confirmed"},
        )
        assert r.status_code == 200 and r.json()["still_unclassified"] is False
        statement(c.paths, "b.csv", "2026-12-20")  # a later statement of the same account
        c.post("/sync")
        assert wait_done(c)["status"] == "done"
        assert [
            u for u in c.get("/unclassified").json() if u["description"] == "Mystery Fund"
        ] == []
        methods = {
            r[0]
            for r in c.app.state.engine.db.reader().execute(
                "SELECT DISTINCT e.method FROM exposures e JOIN snapshots s USING(snapshot_id) "
                "WHERE s.statement_date = '2026-12-20' AND e.source_holding = 'Mystery Fund'"
            )
        }
        assert methods == {"proxy"}  # the classification was applied to the new statement
    finally:
        finish(c)


def test_a_contact_saved_before_a_run_turns_look_through_on_for_that_run(tmp_path):
    c = engine_client(tmp_path)
    try:
        eng = c.app.state.engine
        assert eng.ctx.classifier.lookthrough is None
        assert c.post("/settings/contact", json={"contact": CONTACT}).status_code == 200
        seen = {}
        orig = eng.job._run

        def spy(run_id, sink):
            seen["lookthrough"] = eng.ctx.classifier.lookthrough is not None
            return orig(run_id, sink)

        eng.job._run = spy
        drop(c.paths, WFR)
        c.post("/sync")
        wait_done(c)
        assert seen["lookthrough"] is True
    finally:
        finish(c)


def test_a_contact_saved_during_a_run_is_used_by_the_next_run(tmp_path):
    pace = Pace(hold_at=3)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        eng = c.app.state.engine
        drop(c.paths, WFR)
        c.post("/sync")
        assert pace.reached.wait(20)
        assert c.post("/settings/contact", json={"contact": CONTACT}).status_code == 200
        assert eng.ctx.classifier.lookthrough is None  # this run keeps the context it started with
        pace.release.set()
        wait_done(c)
        c.post("/sync")
        wait_done(c)
        assert eng.ctx.classifier.lookthrough is not None
    finally:
        pace.release.set()
        finish(c)


# (2) a stop is noticed between a file's steps -------------------------------------------------
@pytest.mark.parametrize("step", ["reconcile", "finalize", "move", "report"])
def test_a_stop_at_each_step_ends_the_run_interrupted_with_no_building_snapshot(tmp_path, step):
    """The stop arrives just *before* each step: the step must notice it and not go on. A hook
    on the work that comes right before the check sets the flag, so the check sees it."""
    import portfolio_xray.importer as importer
    import portfolio_xray.sync as sync_mod

    c = engine_client(tmp_path)
    eng = c.app.state.engine
    mp = pytest.MonkeyPatch()
    reached = threading.Event()
    stop = lambda: (eng.job._stop.set(), reached.set())  # noqa: E731
    try:
        statement(c.paths, "a.csv", "2026-11-20")
        if step == "reconcile":  # the last position's own work, then the check, then reconcile
            real = eng.db.repo.insert_exposure
            n = {"rows": 0}

            def last_row(*a, **k):
                n["rows"] += 1
                if n["rows"] == 2:  # the statement has two positions: the stop lands on the last
                    stop()
                return real(*a, **k)

            mp.setattr(eng.db.repo, "insert_exposure", last_row)
        elif step == "finalize":  # after the build, before the snapshot is made visible
            real = importer.build_snapshot
            mp.setattr(importer, "build_snapshot", lambda *a, **k: (real(*a, **k), stop())[0])
        elif step == "move":  # after the import, before the file is moved
            real = sync_mod.import_file
            mp.setattr(sync_mod, "import_file", lambda *a, **k: (real(*a, **k), stop())[0])
        else:  # after the last file, before the report
            real = sync_mod._refresh_stale
            mp.setattr(sync_mod, "_refresh_stale", lambda *a, **k: (real(*a, **k), stop())[0])
        c.post("/sync")
        wait_done(c)
        assert reached.is_set(), step
        snap = c.get("/sync").json()
        assert snap["status"] == "interrupted", (step, snap["status"])
        db = sqlite3.connect(c.paths.db)
        assert (
            db.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0] == 0
        )
        assert (
            db.execute("SELECT status FROM sync_runs ORDER BY run_id DESC").fetchone()[0]
            == "interrupted"
        )
        if step in ("reconcile", "finalize"):  # the statement never became visible
            assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
        if (
            step == "report"
        ):  # the file was finished and moved before the stop: only the report is lost
            assert (c.paths.processed / "a.csv").exists()
            assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
        else:
            assert (c.paths.inbox / "a.csv").exists()  # still waiting; imported again next time
            assert not list(c.paths.processed.iterdir()) and not list(c.paths.failed.iterdir())
    finally:
        mp.undo()
        finish(c)


def test_a_stop_after_the_last_position_of_a_30000_row_statement_ends_the_engine_within_3_seconds(
    tmp_path,
):
    c = engine_client(tmp_path)
    try:
        eng = c.app.state.engine
        rows = "\n".join(
            f"Acme,A-1,Main,taxable,S{i},Stock {i},STOCK,{100 + i}.00,2026-11-20"
            for i in range(30000)
        )
        c.paths.inbox.mkdir(parents=True, exist_ok=True)
        (c.paths.inbox / "big.csv").write_text(HDR + rows + "\n")
        c.post("/sync")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:  # wait for the last position to be counted
            f = c.get("/sync").json()["files"]
            if f and f[0]["total"] and f[0]["done"] >= f[0]["total"]:
                break
            time.sleep(0.002)
        t = time.monotonic()
        ended = eng.stop(grace=15)
        took = time.monotonic() - t
        assert ended and took < 3.0, took
        db = sqlite3.connect(c.paths.db)
        assert db.execute("SELECT status FROM sync_runs ORDER BY run_id DESC").fetchone()[0] in (
            "interrupted",
            "done",  # only if the whole run finished in the instant before the stop
        )
        assert (
            db.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0] == 0
        )
    finally:
        c.__exit__(None, None, None)


def test_when_the_grace_runs_out_the_engine_marks_the_run_interrupted_and_discards_building(
    tmp_path,
):
    pace = Pace(hold_at=4)  # the run is stuck inside a position and will not see the stop
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        eng = c.app.state.engine
        drop(c.paths, WFR)
        c.post("/sync")
        assert pace.reached.wait(20)
        building = (
            eng.db.reader()
            .execute("SELECT COUNT(*) FROM snapshots WHERE status='building'")
            .fetchone()[0]
        )
        assert building == 1
        ended = eng.stop(grace=0.5)  # far too short: the run cannot get out
        assert ended is False
        db = sqlite3.connect(c.paths.db)
        assert (
            db.execute("SELECT status FROM sync_runs ORDER BY run_id DESC").fetchone()[0]
            == "interrupted"
        )
        assert (
            db.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0] == 0
        )
    finally:
        pace.release.set()
        eng.job.join(30)
        eng.stop(grace=15)
        c.__exit__(None, None, None)


# (3) a backup does not wait for a run ---------------------------------------------------------
def test_a_backup_answers_within_two_seconds_while_a_run_is_held_mid_file_and_is_intact(tmp_path):
    pace = Pace()
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        eng = c.app.state.engine
        drop(c.paths, WFR)
        c.post("/sync")
        wait_done(c)
        before = 99  # the Wealthfront sample: 99 positions, all committed
        lines = WFR.read_text().splitlines()
        lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
        (c.paths.inbox / "later.csv").write_text("\n".join(lines))
        pace.hold(6)
        c.post("/sync")
        assert pace.reached.wait(20)
        assert eng.db.lock.owner() is not None  # the run is inside its write transaction
        t = time.perf_counter()
        r = c.post("/backup")
        took = time.perf_counter() - t
        assert r.status_code == 200 and took < 2.0, took
        copy = sqlite3.connect(c.paths.backups / r.json()["name"])
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("PRAGMA foreign_key_check").fetchall() == []
        # The copy is the last committed state. That may include the snapshot being built (its
        # positions are committed before its exposures); starting the engine on a copy runs the
        # same recovery as any start, which removes it, and what is left is the earlier state.
        from portfolio_xray.db.repo import Repo

        copy.row_factory = sqlite3.Row
        copy.execute("PRAGMA foreign_keys = ON")  # as the engine opens every connection
        repo = Repo(copy)
        recovered = repo.recover_on_start()
        assert recovered["runs"] == 1  # the run that was going when the copy was taken
        assert copy.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == before
        assert (
            copy.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0]
            == 0
        )
        assert (
            copy.execute("SELECT SUM(value_cents) FROM v_current_exposures").fetchone()[0]
            == 13496502
        )
        pace.release.set()
        wait_done(c)
    finally:
        pace.release.set()
        finish(c)


# (4) testserver is not an allowed Host --------------------------------------------------------
def test_a_request_with_host_testserver_gets_403_and_loopback_gets_through(tmp_path):
    c = engine_client(tmp_path)
    try:
        assert c.get("/health", headers={**HEADERS, "Host": "testserver"}).status_code == 403
        assert c.get("/health", headers={**HEADERS, "Host": "127.0.0.1:8502"}).status_code == 200
        assert c.base_url.host == "127.0.0.1" and LOOPBACK.endswith(":8502")
    finally:
        finish(c)


# (5) the unnamed_account item carries the file's hash -----------------------------------------
def test_two_nameless_files_from_one_source_naming_one_closes_only_its_item(tmp_path):
    c = engine_client(tmp_path)
    try:
        c.paths.inbox.mkdir(parents=True, exist_ok=True)
        (c.paths.inbox / "one.csv").write_text("description,market_value\nSavings,100.00\n")
        (c.paths.inbox / "two.csv").write_text("description,market_value\nChecking,200.00\n")
        c.post("/sync")
        wait_done(c)
        items = [
            i
            for i in c.app.state.engine.db.reader().execute(
                "SELECT ref FROM review_items WHERE kind='unnamed_account' AND status='open'"
            )
        ]
        import json

        refs = [json.loads(i[0]) for i in items]
        assert len(refs) == 2 and all(r.get("file_hash") for r in refs)
        files = c.get("/review/files").json()
        assert len(files) == 2
        one = next(f for f in files if f["filename"] == "one.csv")
        assert c.post(f"/files/{one['file_hash']}/name", json={"name": "Joint"}).status_code == 200
        c.post("/sync")
        assert wait_done(c)["status"] == "done"
        open_hashes = {
            json.loads(r[0]).get("file_hash")
            for r in c.app.state.engine.db.reader().execute(
                "SELECT ref FROM review_items WHERE kind='unnamed_account' AND status='open'"
            )
        }
        two = next(f for f in c.get("/review/files").json() if f["filename"] == "two.csv")
        assert open_hashes == {two["file_hash"]}  # only the named file's item closed
        assert [f["filename"] for f in c.get("/review/files").json()] == ["two.csv"]
    finally:
        finish(c)


_ = FID


# a save does not wait for a whole large file ---------------------------------------------------
def test_a_save_during_a_large_statement_waits_for_a_few_hundred_positions_not_the_file(tmp_path):
    pace = Pace(delay=0.001)  # about 1 ms a position: 8,000 positions take about 8 s
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        rows = "\n".join(
            f"Acme,A-1,Main,taxable,S{i},Stock {i},STOCK,{100 + i}.00,2026-11-20"
            for i in range(8000)
        )
        c.paths.inbox.mkdir(parents=True, exist_ok=True)
        (c.paths.inbox / "big.csv").write_text(HDR + rows + "\n")
        eng = c.app.state.engine
        with eng.db.write() as repo:
            repo.conn.execute(
                "INSERT INTO accounts (account_key, institution, label, authoritative_source) "
                "VALUES ('k1','x','X','x')"
            )
        c.post("/sync")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            f = c.get("/sync").json()["files"]
            if f and f[0]["done"] >= 500:
                break
            time.sleep(0.01)
        took = []
        for t in ("IRA", "Roth", "401k", "HSA", "taxable"):
            t0 = time.perf_counter()
            r = c.post("/accounts/k1/type", json={"account_type": t})
            took.append(time.perf_counter() - t0)
            assert r.status_code == 200
            time.sleep(0.4)
        snap = c.get("/sync").json()
        assert snap["status"] == "running", (
            "the run ended before the saves did; they did not overlap"
        )
        assert max(took) < 2.0, took
        wait_done(c, 120)
    finally:
        finish(c)
