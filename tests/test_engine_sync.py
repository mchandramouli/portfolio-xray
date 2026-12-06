"""The sync as a job in the engine (task 3.16). In-process engine, framework test client,
offline. The run is a thread; nothing here starts a child process."""

import json
import re
import sqlite3
import threading
import time

import pytest

from engine_helpers import (
    FID,
    WFA,
    WFR,
    WSC,
    Pace,
    drop,
    engine_client,
    pace_context,
    wait_done,
    wait_for,
)
from portfolio_xray.paths import INBOX_ENV

AMOUNT = re.compile(r"\d\.\d")
WFR_TOTAL = 13496502


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def finish(c):
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def total(c):
    return (
        c.app.state.engine.db.reader()
        .execute("SELECT COALESCE(SUM(value_cents), 0) FROM v_current_exposures")
        .fetchone()[0]
    )


def test_three_posts_in_a_row_start_one_run(tmp_path):
    pace = Pace(hold_at=3)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, FID, WFR)
        a = c.post("/sync").json()
        assert pace.reached.wait(20)
        b = c.post("/sync").json()
        d = c.post("/sync").json()
        assert (a["started"], b["started"], d["started"]) == (True, False, False)
        assert a["run_id"] == b["run_id"] == d["run_id"]
        pace.release.set()
        wait_done(c)
        n = c.app.state.engine.db.reader().execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0]
        assert n == 1
    finally:
        pace.release.set()
        finish(c)


def test_polling_during_a_slow_sync_shows_each_file_go_waiting_working_done_and_is_fast(tmp_path):
    pace = Pace(delay=0.004)  # about 1 s for the two files
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, FID, WFR)
        assert c.get("/sync").json()["status"] == "idle"
        c.post("/sync")
        seen, worst, polls = {}, 0.0, 0
        while True:
            t = time.perf_counter()
            s = c.get("/sync").json()
            worst = max(worst, time.perf_counter() - t)
            polls += 1
            for f in s["files"]:
                hist = seen.setdefault(f["name"], [])
                if not hist or hist[-1] != f["status"]:
                    hist.append(f["status"])
            if s["status"] != "running":
                break
            time.sleep(0.005)
        assert s["status"] == "done" and polls > 10
        assert len(seen) == 2
        first, second = sorted(seen, key=str.lower)
        assert seen[second] == ["waiting", "working", "done"], seen  # waits for the first
        assert seen[first][-2:] == ["working", "done"], seen
        assert worst < 1.0, worst  # the exit check; in practice a few milliseconds
    finally:
        finish(c)


def test_a_poll_is_answered_while_the_run_holds_the_write_lock(tmp_path):
    pace = Pace(hold_at=3)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, WSC)
        c.post("/sync")
        assert pace.reached.wait(20)
        eng = c.app.state.engine
        assert eng.db.lock.owner() is not None  # the run is inside a write transaction
        t = time.perf_counter()
        s = c.get("/sync").json()
        c.get("/state")
        assert time.perf_counter() - t < 1.0
        assert s["files"][0]["status"] == "working" and s["files"][0]["done"] >= 2
    finally:
        pace.release.set()
        finish(c)


def test_a_finished_run_reports_a_summary_with_no_amount_in_its_file_lines(tmp_path):
    c = engine_client(tmp_path)
    try:
        drop(c.paths, FID, WFR, WSC, WFA)
        c.post("/sync")
        s = wait_done(c)
        assert s["status"] == "done" and s["reason"] is None
        sm = s["summary"]
        assert {f["status"] for f in sm["files"]} == {"done"}
        assert sum(a["total_cents"] for a in sm["accounts"]) == 1098262803
        assert not AMOUNT.search(json.dumps(sm["files"]))
        assert not AMOUNT.search(json.dumps(s["files"]))
        assert not AMOUNT.search(" ".join(s["activity"]))
    finally:
        finish(c)


def test_a_stop_leaves_the_run_interrupted_no_building_snapshot_and_the_views_unchanged(tmp_path):
    pace = Pace()
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, WFR)
        c.post("/sync")
        wait_done(c)
        assert total(c) == WFR_TOTAL
        lines = WFR.read_text().splitlines()  # a later statement, held part-way, then a stop
        lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
        (c.paths.inbox / "later.csv").write_text("\n".join(lines))
        pace.hold(7)
        c.post("/sync")
        assert pace.reached.wait(20)
        eng = c.app.state.engine
        reader = eng.db.reader()
        assert (
            reader.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0]
            == 1
        )
        assert total(c) == WFR_TOTAL  # the view stayed on the earlier statement
        done = {}
        stopper = threading.Thread(target=lambda: done.setdefault("ended", eng.stop(grace=15)))
        t0 = time.monotonic()
        stopper.start()
        time.sleep(0.2)
        pace.release.set()  # the run reaches its next position and sees the stop
        stopper.join(20)
        assert not stopper.is_alive() and done["ended"] is True and time.monotonic() - t0 < 15
        snap = eng.job.snapshot()
        assert snap["status"] == "interrupted"
        assert snap["reason"] == (
            "The run was stopped before it finished. The unfinished files are waiting; "
            "start it again to continue."
        )
        assert {f["status"] for f in snap["files"]} == {"waiting"}
    finally:
        pace.release.set()
        c.__exit__(None, None, None)
    db = sqlite3.connect(c.paths.db)
    assert db.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0] == 0
    assert (
        db.execute("SELECT status FROM sync_runs ORDER BY run_id DESC").fetchone()[0]
        == "interrupted"
    )
    assert db.execute("SELECT SUM(value_cents) FROM v_current_exposures").fetchone()[0] == WFR_TOTAL
    assert (c.paths.inbox / "later.csv").exists()  # the file is still waiting
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_four_runs_leave_three_backups(tmp_path):
    c = engine_client(tmp_path)
    try:
        for i in range(4):
            (c.paths.inbox).mkdir(parents=True, exist_ok=True)
            lines = WFR.read_text().splitlines()
            lines[0] = lines[0].replace("11/27/2026", f"12/{i + 1:02d}/2026")
            (c.paths.inbox / f"w{i}.csv").write_text("\n".join(lines))
            assert c.post("/sync").json()["started"]
            assert wait_done(c)["status"] == "done"
        names = sorted(p.name for p in c.paths.backups.glob("portfolio-*.db"))
        assert len(names) == 3, names
        db = sqlite3.connect(c.paths.backups / names[-1])
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 4
        import stat

        assert stat.S_IMODE((c.paths.backups / names[-1]).stat().st_mode) == 0o600
    finally:
        finish(c)


def test_a_failed_run_says_so_in_a_plain_sentence_and_the_engine_stays_usable(
    tmp_path, monkeypatch
):
    c = engine_client(tmp_path)
    try:
        drop(c.paths, WFR)
        import portfolio_xray.sync as sync_mod

        real = sync_mod.scan_inbox
        monkeypatch.setattr(
            sync_mod,
            "scan_inbox",
            lambda p: (_ for _ in ()).throw(RuntimeError("secret detail 12345")),
        )
        c.post("/sync")
        s = wait_done(c)
        assert s["status"] == "failed"
        assert s["reason"] == "The run stopped because of an error. Start it again to try again."
        assert "12345" not in json.dumps(s) and "secret" not in json.dumps(s)
        db = c.app.state.engine.db.reader()
        assert db.execute("SELECT status FROM sync_runs").fetchone()[0] == "failed"
        monkeypatch.setattr(sync_mod, "scan_inbox", real)
        assert c.post("/sync").json()["started"] is True
        assert wait_done(c)["status"] == "done"
    finally:
        finish(c)


def test_the_engine_exits_inside_the_grace_period_when_idle(tmp_path):
    c = engine_client(tmp_path)
    t = time.monotonic()
    ended = c.app.state.engine.stop(grace=15)
    assert ended and time.monotonic() - t < 2
    c.__exit__(None, None, None)


def test_no_child_process_and_no_progress_tables_remain(tmp_path):
    from pathlib import Path

    src = Path(__file__).parent.parent / "src/portfolio_xray"
    assert not (src / "background.py").exists() and not (src / "synclock.py").exists()
    # the sync is a thread: only the two launchers (`portfolio ui` and `portfolio start`) start
    # processes, and neither opens the database
    users = sorted(p.name for p in src.rglob("*.py") if "Popen" in p.read_text())
    assert users == ["cli.py", "supervisor.py"], users
    text = "\n".join(p.read_text() for p in src.rglob("*.py"))
    for gone in (
        "PORTFOLIO_SYNC_COMMAND",
        "sync_files",
        "sync_activity",
        "DbSink",
        "fcntl",
    ):
        assert gone not in text, gone
    sql = (src / "db/migrations/0001_init.sql").read_text()
    assert "sync_files" not in sql and "sync_activity" not in sql
    for col in ("pid", "heartbeat_at", "stage_done", "eta_seconds"):
        assert col not in sql
    _ = wait_for
