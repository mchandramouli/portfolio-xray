"""Purge my data (task 3.35): the engine call, the files, the guard, the memory, the file's own
bytes and the command. In-process engine, offline, the four sample statements on the shipped
bundle. Placeholder contact only; nothing here is read from a real folder."""

import hashlib
import shutil
import sqlite3

import pytest
from typer.testing import CliRunner

from engine_helpers import (
    FID,
    WFA,
    WFR,
    WSC,
    Pace,
    drop,
    engine_client,
    offline_ctx,
    pace_context,
    wait_done,
)
from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.engine.context import build_context
from portfolio_xray.paths import INBOX_ENV
from test_lookup_age import Counting
from test_never_looked_through import OffersAFiling

CONTACT = "Test Person person@example.invalid"
NONUM = (
    __import__("pathlib").Path(__file__).parent / "fixtures/brokers/generic/no_account_number.csv"
)
SAMPLES = [FID, WSC, WFR, WFA]
VANG = "VANG 500 INDEX TRUST"  # a plan holding with no symbol: Unclassified until classified
runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))  # the shipped lookups


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


class StoresWhatItIsAsked(OffersAFiling):
    """The stub's filing carries the series that was asked for, so it is stored under it and the
    next run finds it, as a real filing would be."""

    def _send(self, method, url, params, body):
        res = super()._send(method, url, params, body)
        if url.startswith("https://www.sec.gov/Archives/") and self.feeds:
            series = self.feeds[-1]
            return type(res)(res.status, res.content.replace(b"S000002839", series.encode()))
        return res


def run_samples(c, files=SAMPLES):
    drop(c.paths, *files)
    assert c.post("/sync").json()["started"]
    s = wait_done(c, 180)
    assert s["status"] == "done", s
    return s


def reader(c):
    return c.app.state.engine.db.reader()


def count(c, table) -> int:
    return reader(c).execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608


def fingerprint(c) -> dict:
    """Each lookup table's row count and a checksum of its rows."""
    out = {}
    for t in Repo.LOOKUP_TABLES:
        h, n = hashlib.sha256(), 0
        for row in reader(c).execute(f"SELECT * FROM {t} ORDER BY rowid"):  # noqa: S608
            h.update(repr(tuple(row)).encode())
            n += 1
        out[t] = (n, h.hexdigest())
    return out


def exposure_rows(c) -> list:
    p = c.get("/exposures").json()
    return sorted(map(repr, p["rows"]))


def listing(paths) -> dict:
    """The statements folders: every file's name, size and modified time."""
    out = {}
    for d in (paths.inbox, paths.processed, paths.failed):
        for f in sorted(d.rglob("*")) if d.exists() else []:
            if f.is_file():
                st = f.stat()
                out[str(f)] = (st.st_size, st.st_mtime_ns)
    return out


def bytes_of_database(paths) -> bytes:
    data = b""
    for suffix in ("", "-wal", "-shm"):
        f = paths.db.with_name(paths.db.name + suffix)
        data += f.read_bytes() if f.exists() else b""
    return data


# --- the two lists ----------------------------------------------------------------------------
def fresh_tables() -> set[str]:
    conn = connect(":memory:")
    migrate(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conn.close()
    return tables - {"schema_migrations"}


USER_TABLES = {
    "accounts", "import_files", "file_account_names", "sync_runs", "snapshots", "positions",
    "exposures", "review_items",
}  # fmt: skip


def test_every_table_is_a_user_table_or_a_lookup_table_and_not_both():
    """A table added to the schema and to neither list fails here, so the author decides."""
    lookup = set(Repo.LOOKUP_TABLES)
    assert lookup == {*Repo.BUNDLE_TABLES, "fund_no_filing"}
    assert not USER_TABLES & lookup
    assert fresh_tables() == USER_TABLES | lookup


def test_the_tables_the_purge_empties_are_every_table_that_is_not_a_lookup_table():
    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    assert set(repo.user_tables()) == USER_TABLES
    conn.execute("CREATE TABLE brand_new (a TEXT)")  # in neither list: the purge empties it
    assert "brand_new" in repo.user_tables()
    conn.execute("INSERT INTO brand_new VALUES ('x')")
    conn.commit()
    repo.purge_user_data()
    assert conn.execute("SELECT COUNT(*) FROM brand_new").fetchone()[0] == 0


# --- the call ---------------------------------------------------------------------------------
def test_a_purge_empties_the_user_tables_and_leaves_every_lookup_table_as_it_was(eng):
    drop(eng.paths, NONUM)  # a file with no account number: waits for a name
    run_samples(eng)
    waiting = eng.get("/review/files").json()
    assert (
        eng.post(f"/files/{waiting[0]['file_hash']}/name", json={"name": "Joint"}).status_code
        == 200
    )
    for t in sorted(USER_TABLES):
        assert count(eng, t) > 0, t
    before = fingerprint(eng)
    assert before["securities"][0] > 1000  # the shipped bundle is really there
    res = eng.post("/purge", json={"overrides": False})
    assert res.status_code == 200, res.text
    for t in sorted(USER_TABLES):
        assert count(eng, t) == 0, t
    assert fingerprint(eng) == before  # row counts and checksums, computed here
    after = eng.get("/state").json()
    assert after["counts"] == {
        "accounts": 0,
        "current_snapshots": 0,
        "current_positions": 0,
        "open_review_items": 0,
    }


def test_files_backups_and_reports_go_and_config_secrets_overrides_and_statements_stay(eng):
    eng.post("/settings/contact", json={"contact": CONTACT})
    eng.post("/settings/openfigi-key", json={"key": "abcd-1234-efgh"})
    paths = eng.paths
    overrides = paths.overrides_file
    overrides.write_text("overrides: []\n")
    run_samples(eng)
    assert eng.post("/backup").status_code == 200
    assert list(paths.backups.iterdir()) and list(paths.reports.iterdir())
    secrets_before = {f.name: f.read_bytes() for f in paths.secrets_dir.rglob("*") if f.is_file()}
    config_before, overrides_before = paths.config_file.read_bytes(), overrides.read_bytes()
    folders = listing(paths)
    assert any("processed" in k for k in folders)
    res = eng.post("/purge", json={"overrides": False}).json()
    assert res["files_deleted"] > 0 and res["overrides_deleted"] is False
    assert list(paths.backups.iterdir()) == [] and list(paths.reports.iterdir()) == []
    assert paths.config_file.read_bytes() == config_before  # byte for byte
    assert overrides.read_bytes() == overrides_before
    assert {f.name: f.read_bytes() for f in paths.secrets_dir.rglob("*") if f.is_file()} == (
        secrets_before
    )
    assert listing(paths) == folders  # the statements folders were not touched
    assert eng.get("/state").json()["contact_set"] is True


def test_with_overrides_true_the_overrides_file_is_deleted_too(eng):
    run_samples(eng)
    eng.post("/classify", json={"description": VANG, "proxy": "VOO", "status": "confirmed"})
    assert eng.paths.overrides_file.exists()
    config_before = eng.paths.config_file.read_bytes() if eng.paths.config_file.exists() else b""
    res = eng.post("/purge", json={"overrides": True}).json()
    assert res["overrides_deleted"] is True and not eng.paths.overrides_file.exists()
    after = eng.paths.config_file.read_bytes() if eng.paths.config_file.exists() else b""
    assert after == config_before


def test_no_backup_is_taken_by_a_purge(eng):
    run_samples(eng)
    eng.post("/purge", json={"overrides": False})
    assert list(eng.paths.backups.iterdir()) == []


# --- the guard --------------------------------------------------------------------------------
def test_a_purge_during_a_run_is_refused_and_deletes_nothing(tmp_path):
    pace = Pace(hold_at=5)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        run_samples(c, [WFR])  # one finished run, so there is data, a report and a backup
        c.post("/backup")
        counts = {t: count(c, t) for t in sorted(USER_TABLES)}
        files = (len(list(c.paths.reports.iterdir())), len(list(c.paths.backups.iterdir())))
        pace.hold(3)
        drop(c.paths, FID)
        assert c.post("/sync").json()["started"]
        assert pace.reached.wait(30)
        r = c.post("/purge", json={"overrides": True})
        assert (
            r.status_code == 400
            and "A run is in progress. Try again when it finishes." in r.json()["error"]
        )
        assert c.get("/sync").json()["status"] == "running"
        pace.release.set()
        wait_done(c, 120)
        assert (len(list(c.paths.reports.iterdir())), len(list(c.paths.backups.iterdir()))) >= files
        assert all(count(c, t) >= counts[t] for t in sorted(USER_TABLES))  # nothing was deleted
    finally:
        pace.release.set()
        c.app.state.engine.job.join(60)
        c.__exit__(None, None, None)


# --- memory -----------------------------------------------------------------------------------
def test_after_a_purge_the_engine_answers_as_on_a_fresh_folder_with_a_contact(eng):
    eng.post("/settings/contact", json={"contact": CONTACT})
    run_samples(eng)
    assert eng.get("/sync").json()["summary"]  # the last run's summary is held in memory
    e = eng.app.state.engine
    ctx_before, write_before, sink_before = e.ctx, e.write_ctx, e.job.sink
    eng.post("/purge", json={"overrides": False})
    s = eng.get("/sync").json()
    assert s["status"] == "idle" and not s["files"] and not s["summary"] and not s["activity"]
    assert eng.get("/exposures").json()["rows"] == []
    assert eng.get("/unclassified").json() == []
    assert eng.get("/filters").json() == []
    for path in ("/review/accounts", "/review/files", "/review/items"):
        assert eng.get(path).json() == []
    assert eng.get("/review/counts").json() == {"by_kind": {}, "held_snapshots": 0}
    assert eng.get("/coverage/accounts").json() == []
    assert eng.get("/warnings").json() == []
    assert eng.get("/state").json()["contact_set"] is True
    assert e.ctx is not ctx_before and e.write_ctx is not write_before
    assert e.job.sink is not sink_before


# --- the same files again ---------------------------------------------------------------------
def move_back(paths) -> int:
    moved = 0
    for f in sorted(paths.processed.iterdir()):
        if f.is_file():
            shutil.move(str(f), str(paths.inbox / f.name))
            moved += 1
    return moved


def test_the_same_files_again_give_the_same_rows_with_zero_requests_and_a_kept_classification(
    tmp_path,
):
    http = StoresWhatItIsAsked(tmp_path / "n")
    fetch = Counting()

    def make(p, repo):
        return build_context(p, repo, FixedSalt("s"), lambda t: fetch(t), http=http)

    c = engine_client(tmp_path, make_ctx=make)
    try:
        c.post("/settings/contact", json={"contact": CONTACT})
        s1 = run_samples(c)
        assert s1["summary"]["new_securities"]["count"] >= 0
        assert c.get("/unclassified").json()
        r = c.post("/classify", json={"description": VANG, "proxy": "VOO", "status": "confirmed"})
        assert r.status_code == 200, r.text
        unclassified_before = {u["description"] for u in c.get("/unclassified").json()}
        assert VANG not in unclassified_before
        rows_before = exposure_rows(c)
        lookups = fingerprint(c)
        c.post("/purge", json={"overrides": False})
        assert c.get("/exposures").json()["rows"] == []
        assert move_back(c.paths) == len(SAMPLES)
        s2 = run_samples(c, [])
        report = __import__("json").loads(
            (c.paths.reports / s2["summary"]["report_file"]).read_text()
        )
        assert all(v["sent"] == 0 for v in report["requests"].values()), report["requests"]
        assert exposure_rows(c) == rows_before  # row for row
        assert {u["description"] for u in c.get("/unclassified").json()} == unclassified_before
        assert fingerprint(c) == lookups
        # without the kept entry the holding is Unclassified again
        c.post("/purge", json={"overrides": True})
        move_back(c.paths)
        run_samples(c, [])
        assert VANG in {u["description"] for u in c.get("/unclassified").json()}
    finally:
        c.app.state.engine.job.join(60)
        c.__exit__(None, None, None)


# --- the file itself --------------------------------------------------------------------------
def test_purged_labels_and_descriptions_are_not_in_the_database_file_or_its_side_files(eng):
    run_samples(eng)
    eng.post("/classify", json={"description": VANG, "proxy": "VOO", "status": "confirmed"})
    labels = [a["label"] for a in eng.get("/review/accounts").json()]
    words = [VANG, *labels]
    assert len(labels) >= 4
    paths = eng.paths
    before = bytes_of_database(paths)
    for w in words:  # the search can find them while they are there
        assert w.encode() in before, w
    eng.post("/purge", json={"overrides": False})
    after = bytes_of_database(paths)
    for w in words:
        assert w.encode() not in after, w
    wal = paths.db.with_name(paths.db.name + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0
    # the file is still a working database with its lookups
    check = sqlite3.connect(str(paths.db))
    assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    check.close()


# --- the command ------------------------------------------------------------------------------
def invoke(root, *args, **kw):
    return runner.invoke(cli.app, [*args, "--data-dir", str(root)], **kw)


@pytest.fixture
def offline_cli(monkeypatch):
    from engine_helpers import free_port

    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))


def test_the_command_asks_for_PURGE_and_yes_skips_it(tmp_path, offline_cli):
    from portfolio_xray.paths import DataPaths

    root = tmp_path / "data"
    paths = DataPaths.for_root(root)
    drop(paths, WFR)
    assert invoke(root, "sync").exit_code == 0
    wrong = invoke(root, "purge", input="no\n")
    assert wrong.exit_code != 0 and "Nothing was deleted" in wrong.output
    assert invoke(root, "accounts", "list").output.strip()  # still there
    paths.overrides_file.write_text("overrides: []\n")
    ok = invoke(root, "purge", input="PURGE\n")
    assert ok.exit_code == 0 and "purged" in ok.output.lower()
    assert paths.overrides_file.exists() and "overrides kept" in ok.output.lower()
    assert "no accounts" in invoke(root, "accounts", "list").output
    again = invoke(root, "purge", "--yes", "--overrides")
    assert again.exit_code == 0 and not paths.overrides_file.exists()
    assert "overrides deleted" in again.output.lower()
