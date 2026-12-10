"""Background run and the one-sync lock (task 3.7). Real child processes, offline."""

import os
import shutil
import signal
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.background import (
    SyncBusy,
    active_run,
    make_is_stale,
    recover_stale_runs,
    start_processing,
    sync_process,
)
from portfolio_xray.db.repo import Repo
from portfolio_xray.paths import INBOX_ENV, DataPaths
from portfolio_xray.synclock import RunLock, is_held

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
HELPER = Path(__file__).parent / "helpers/slow_sync.py"
RECORDED_PATH = Path(__file__).parent / "fixtures/yfinance/holdings.json"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def slow_command(pause):
    def build(paths, run_id):
        return [sys.executable, str(HELPER), str(paths.root), str(run_id), str(pause)]

    return build


def setup(tmp_path, *files):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    for f in files:
        shutil.copy(f, paths.inbox)
    return paths


def reader(paths):
    c = sqlite3.connect(f"file:{paths.db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def wait_for(cond, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def run_status(paths, run_id):
    return (
        reader(paths)
        .execute("SELECT status FROM sync_runs WHERE run_id=?", (run_id,))
        .fetchone()[0]
    )


def files_of(paths, run_id):
    return {
        r["name"]: dict(r)
        for r in reader(paths).execute("SELECT * FROM sync_files WHERE run_id=?", (run_id,))
    }


def stop(paths, run_id):
    """Kill a child still running, so a failed test leaves nothing behind."""
    pid = reader(paths).execute("SELECT pid FROM sync_runs WHERE run_id=?", (run_id,)).fetchone()
    if pid and pid[0]:
        try:
            os.kill(pid[0], signal.SIGKILL)
        except ProcessLookupError:
            pass


# --- the lock file -------------------------------------------------------------------------
def test_the_process_lock_is_exclusive_and_released_on_close(tmp_path):
    p = tmp_path / "x.lock"
    assert is_held(p) is False
    a, b = RunLock(p), RunLock(p)
    assert a.acquire() and is_held(p) is True and not b.acquire()
    a.release()
    assert is_held(p) is False and b.acquire()
    b.release()


# --- the database claim --------------------------------------------------------------------
def test_claim_creates_one_run_and_a_second_claim_returns_it(tmp_path):
    repo = Repo.open(tmp_path / "p.db")
    rid, created = repo.claim_sync_run(None, lambda row: False)
    again, created2 = repo.claim_sync_run(None, lambda row: False)
    assert (created, created2, again) == (True, False, rid)
    assert repo.conn.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 1


def test_a_stale_claim_is_interrupted_and_replaced(tmp_path):
    repo = Repo.open(tmp_path / "p.db")
    old, _ = repo.claim_sync_run(None, lambda row: False)
    new, created = repo.claim_sync_run(None, lambda row: True)
    assert created and new != old
    assert repo.get_sync_run(old)["status"] == "interrupted"


# --- real processes ------------------------------------------------------------------------
def test_two_starts_in_a_row_launch_one_sync(tmp_path):
    paths = setup(tmp_path, FID, WFR)
    a = start_processing(paths, command=slow_command(3))
    run_id = a.run_id
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        b = start_processing(paths, command=slow_command(3))
        assert (a.started, b.started, b.run_id) == (True, False, run_id)
        assert reader(paths).execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 1
        # a third, from another connection, entirely separate from the first two
        assert start_processing(paths, command=slow_command(3)).started is False
        wait_for(lambda: run_status(paths, run_id) == "done", 60)
    finally:
        stop(paths, run_id)
    assert reader(paths).execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 1
    assert reader(paths).execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2
    assert sorted(p.name for p in paths.processed.iterdir()) == sorted([FID.name, WFR.name])


def test_start_returns_at_once_and_the_app_can_read_progress_while_it_runs(tmp_path):
    paths = setup(tmp_path, FID)
    t = time.monotonic()
    a = start_processing(paths, command=slow_command(4))
    assert time.monotonic() - t < 2.0  # the sync itself takes much longer than this
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        # routine updates are throttled, so the row catches up within about a second
        f = wait_for(lambda: (r := files_of(paths, a.run_id)[FID.name])["total"] == 9 and r, 10)
        assert f["status"] == "working" and f["done"] >= 1
        assert is_held(paths.root / "sync.lock") is True
        assert active_run(Repo.open(paths.db), paths)["run_id"] == a.run_id
        wait_for(lambda: run_status(paths, a.run_id) == "done", 60)
    finally:
        stop(paths, a.run_id)
    assert is_held(paths.root / "sync.lock") is False
    assert files_of(paths, a.run_id)[FID.name]["status"] == "done"


def test_killing_the_sync_then_restarting_lists_unfinished_files_as_waiting(tmp_path):
    paths = setup(tmp_path, FID, WFR)
    a = start_processing(paths, command=slow_command(30))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        pid = reader(paths).execute("SELECT pid FROM sync_runs").fetchone()[0]
        assert run_status(paths, a.run_id) == "running"
        os.kill(pid, signal.SIGKILL)  # no cleanup runs: the row still says "running"
        wait_for(lambda: is_held(paths.root / "sync.lock") is False)
        assert run_status(paths, a.run_id) == "running"
        # the app starts again: the stale lock is cleared as the context is built
        ctx = cli.make_context(paths.root, FixedSalt("s"), lambda t: None)
        assert run_status(paths, a.run_id) == "interrupted"
        files = files_of(paths, a.run_id)
        assert {f["status"] for f in files.values()} == {"waiting"}
        assert all(f["done"] == 0 for f in files.values())
        # the half-imported file left no snapshot, no exposure and no import mark behind
        assert ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
        assert ctx.repo.conn.execute("SELECT COUNT(*) FROM exposures").fetchone()[0] == 0
        # both files are still in the inbox and listed as waiting
        from portfolio_xray.sync import scan_inbox

        assert sorted(f.name for f in scan_inbox(paths)) == sorted([FID.name, WFR.name])
        ctx.repo.close()
        # pressing the button again starts a fresh run that completes
        b = start_processing(paths, command=slow_command(0))
        assert b.started and b.run_id != a.run_id
        wait_for(lambda: run_status(paths, b.run_id) == "done", 60)
    finally:
        stop(paths, a.run_id)
    assert reader(paths).execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2
    assert list(paths.inbox.iterdir()) == []


def test_a_kill_during_a_start_is_cleared_by_the_next_start_without_restarting_the_app(tmp_path):
    paths = setup(tmp_path, FID)
    a = start_processing(paths, command=slow_command(30))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        os.kill(reader(paths).execute("SELECT pid FROM sync_runs").fetchone()[0], signal.SIGKILL)
        wait_for(lambda: is_held(paths.root / "sync.lock") is False)
        b = start_processing(paths, command=slow_command(0))  # no restart in between
        assert b.started and b.run_id != a.run_id
        wait_for(lambda: run_status(paths, b.run_id) == "done", 60)
    finally:
        stop(paths, a.run_id)
    assert run_status(paths, a.run_id) == "interrupted"


def test_a_container_stop_is_an_interrupt_not_a_silent_death(tmp_path):
    paths = setup(tmp_path, FID, WFR)
    a = start_processing(paths, command=slow_command(30))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        os.kill(reader(paths).execute("SELECT pid FROM sync_runs").fetchone()[0], signal.SIGTERM)
        wait_for(lambda: run_status(paths, a.run_id) == "interrupted", 30)
    finally:
        stop(paths, a.run_id)
    assert {f["status"] for f in files_of(paths, a.run_id).values()} == {"waiting"}
    assert reader(paths).execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
    assert is_held(paths.root / "sync.lock") is False


# --- staleness rules -----------------------------------------------------------------------
def row(started, beat):
    return {"started_at": started, "heartbeat_at": beat}


def test_a_just_launched_run_gets_a_grace_period_before_it_counts_as_dead(tmp_path):
    from datetime import UTC, datetime

    paths = DataPaths.for_root(tmp_path)
    now = datetime(2026, 11, 30, 12, 0, 30, tzinfo=UTC)
    stale = make_is_stale(paths, now=lambda: now)  # nobody holds the lock file
    assert stale(row("2026-11-30T12:00:20+00:00", None)) is False  # 10 s old, no heartbeat yet
    assert stale(row("2026-11-30T11:59:00+00:00", None)) is True  # 90 s old, never beat
    assert stale(row("2026-11-30T11:59:00+00:00", "2026-11-30T12:00:25+00:00")) is True


def test_a_live_lock_means_not_stale_whatever_the_heartbeat_says(tmp_path):
    from datetime import UTC, datetime

    paths = DataPaths.for_root(tmp_path)
    lock = RunLock(paths.root / "sync.lock")
    assert lock.acquire()
    try:
        stale = make_is_stale(paths, now=lambda: datetime(2030, 1, 1, tzinfo=UTC))
        assert stale(row("2026-11-30T11:00:00+00:00", "2026-11-30T11:00:05+00:00")) is False
    finally:
        lock.release()


def test_sync_process_refuses_when_another_holds_the_lock(tmp_path):
    paths = setup(tmp_path)
    lock = RunLock(paths.root / "sync.lock")
    assert lock.acquire()
    try:
        with pytest.raises(SyncBusy):
            sync_process(paths.root, None, make_ctx=lambda d: pytest.fail("must not start"))
    finally:
        lock.release()


def test_recover_does_nothing_when_idle_or_live(tmp_path):
    paths = setup(tmp_path)
    repo = Repo.open(paths.db)
    assert recover_stale_runs(repo, paths) == []
    rid, _ = repo.claim_sync_run(None, lambda r: False)
    lock = RunLock(paths.root / "sync.lock")
    lock.acquire()
    try:
        assert (
            recover_stale_runs(repo, paths) == [] and repo.get_sync_run(rid)["status"] == "running"
        )
    finally:
        lock.release()
    repo.conn.execute("UPDATE sync_runs SET started_at = '2020-01-01T00:00:00+00:00'")
    repo.conn.commit()
    assert recover_stale_runs(repo, paths) == [rid]


def test_the_cli_background_flag_starts_one_run(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from portfolio_xray import background

    paths = setup(tmp_path, FID)
    monkeypatch.setattr(background, "child_command", slow_command(2))
    monkeypatch.setattr(background, "start_processing.__defaults__", None, raising=False)
    started = []
    real = background.start_processing

    def fake(p, **kw):
        started.append(1)
        return real(p, command=slow_command(2))

    monkeypatch.setattr(background, "start_processing", fake)
    r = CliRunner().invoke(cli.app, ["sync", "--background", "--data-dir", str(paths.root)])
    try:
        assert r.exit_code == 0 and "started run 1" in r.output
        wait_for(lambda: run_status(paths, 1) == "done", 60)
    finally:
        stop(paths, 1)


# --- mounts that do not enforce locks (found running the container on Docker Desktop for Mac) ---
def test_locks_enforced_is_true_on_a_normal_folder(tmp_path):
    from portfolio_xray.synclock import locks_enforced

    assert locks_enforced(tmp_path / "plain") is True
    assert list((tmp_path / "plain").iterdir()) == []  # the probe leaves nothing behind


def test_on_a_mount_that_does_not_enforce_locks_the_heartbeat_decides(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from portfolio_xray import background

    paths = DataPaths.for_root(tmp_path)
    monkeypatch.setattr(background, "locks_enforced", lambda folder: False)
    # a live run holds the lock and is beating; with locks unenforced the lock says nothing
    lock = RunLock(paths.root / "sync.lock")
    assert lock.acquire()
    try:
        now = datetime(2026, 12, 1, 12, 0, 30, tzinfo=UTC)
        stale = make_is_stale(paths, now=lambda: now)
        assert stale(row("2026-12-01T11:50:00+00:00", "2026-12-01T12:00:28+00:00")) is False
        assert stale(row("2026-12-01T11:50:00+00:00", "2026-12-01T11:58:00+00:00")) is True
    finally:
        lock.release()


def test_the_page_warns_when_locks_are_not_enforced(tmp_path, monkeypatch):
    from portfolio_xray import synclock

    monkeypatch.setattr(synclock, "_enforced", {})
    monkeypatch.setattr(synclock, "fcntl", None)  # cannot tell: no warning
    assert synclock.locks_enforced(tmp_path) is None
