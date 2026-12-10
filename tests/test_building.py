"""Snapshots are invisible until complete (task 3.7b). Real child processes, offline."""

import os
import signal
import sqlite3

import pytest

from portfolio_xray.background import start_processing
from portfolio_xray.db.repo import Repo
from portfolio_xray.synclock import is_held
from test_background import (
    FID,
    WFR,
    reader,
    run_status,
    setup,
    slow_command,
    stop,
    wait_for,
)

WFR_TOTAL = 13496502


def later_copy(paths, name="later.csv", date="12/04/2026"):
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", date)
    (paths.inbox / name).write_text("\n".join(lines))


def consistent(c):
    """Every current snapshot is complete: each valued position's exposures sum to it."""
    bad = c.execute(
        "SELECT p.position_id FROM positions p JOIN v_current_snapshots cs "
        "ON cs.snapshot_id = p.snapshot_id LEFT JOIN exposures e ON e.position_id = p.position_id "
        "WHERE p.market_value_cents IS NOT NULL GROUP BY p.position_id "
        "HAVING COALESCE(SUM(e.value_cents), 0) != p.market_value_cents"
    ).fetchall()
    return not bad


def current(c):
    return [
        tuple(r) for r in c.execute("SELECT snapshot_id, statement_date FROM v_current_snapshots")
    ]


def exposure_total(c):
    return c.execute("SELECT COALESCE(SUM(value_cents), 0) FROM v_current_exposures").fetchone()[0]


def first_sync(paths):
    r = start_processing(paths, command=slow_command(0))
    wait_for(lambda: run_status(paths, r.run_id) == "done", 60)
    for f in paths.root.glob("ready-*"):
        f.unlink()
    return r


def test_a_later_statement_stays_invisible_until_complete(tmp_path):
    paths = setup(tmp_path, WFR)
    first_sync(paths)
    before = current(reader(paths))
    assert len(before) == 1 and exposure_total(reader(paths)) == WFR_TOTAL
    later_copy(paths)
    r = start_processing(paths, command=slow_command(4))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        c = reader(paths)
        statuses = [x[0] for x in c.execute("SELECT status FROM snapshots ORDER BY snapshot_id")]
        assert statuses == ["active", "building"]
        for _ in range(5):  # poll while the later statement is half built
            assert consistent(c) and current(c) == before and exposure_total(c) == WFR_TOTAL
        wait_for(lambda: run_status(paths, r.run_id) == "done", 60)
    finally:
        stop(paths, r.run_id)
    c = reader(paths)
    assert [x[1] for x in current(c)] == ["2026-12-04"] and consistent(c)
    assert exposure_total(c) == WFR_TOTAL


def test_a_same_date_replacement_keeps_the_old_one_until_the_new_is_complete(tmp_path):
    paths = setup(tmp_path, WFR)
    first_sync(paths)
    before = current(reader(paths))
    (paths.inbox / "again.csv").write_text(WFR.read_text() + "\n")  # same date, new hash
    r = start_processing(paths, command=slow_command(4))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        c = reader(paths)
        assert current(c) == before and consistent(c) and exposure_total(c) == WFR_TOTAL
        assert (
            c.execute("SELECT COUNT(*) FROM snapshots WHERE status != 'building'").fetchone()[0]
            == 1
        )
        wait_for(lambda: run_status(paths, r.run_id) == "done", 60)
    finally:
        stop(paths, r.run_id)
    c = reader(paths)
    assert c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    assert current(c)[0][0] != before[0][0] and consistent(c) and exposure_total(c) == WFR_TOTAL


def test_after_a_kill_and_before_recovery_the_current_view_is_unchanged(tmp_path):
    paths = setup(tmp_path, WFR)
    first_sync(paths)
    before = current(reader(paths))
    later_copy(paths)
    r = start_processing(paths, command=slow_command(60))
    try:
        wait_for(lambda: (paths.root / "ready-1").exists())
        pid = (
            reader(paths).execute("SELECT pid FROM sync_runs WHERE status='running'").fetchone()[0]
        )
        os.kill(pid, signal.SIGKILL)
        wait_for(lambda: is_held(paths.root / "sync.lock") is False)
        c = reader(paths)  # no recovery has run
        assert run_status(paths, r.run_id) == "running"
        assert current(c) == before and consistent(c) and exposure_total(c) == WFR_TOTAL
        assert (
            c.execute("SELECT COUNT(*) FROM snapshots WHERE status = 'building'").fetchone()[0] == 1
        )
        repo = Repo.open(paths.db)
        from portfolio_xray.background import recover_stale_runs

        recover_stale_runs(repo, paths)
        assert (
            repo.conn.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[
                0
            ]
            == 0
        )
        assert current(repo.conn) == before
    finally:
        stop(paths, r.run_id)


def test_building_is_ignored_by_every_reader(tmp_path):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.sync import run_sync
    from portfolio_xray.ui import queries as q

    paths = setup(tmp_path, WFR)
    ctx = cli.make_context(paths.root, FixedSalt("s"), lambda t: None)
    run_sync(ctx)
    repo = ctx.repo
    key = repo.conn.execute("SELECT account_key FROM accounts").fetchone()[0]
    sid = repo.conn.execute("SELECT snapshot_id FROM snapshots").fetchone()[0]
    repo.insert_snapshot(key, "2027-01-01", "file", "wealthfront", "building", True)
    repo.commit()
    assert [r["statement_date"] for r in repo.latest_statement_dates()] == ["2026-11-27"]
    assert repo.previous_snapshot(key, "2028-01-01")["snapshot_id"] == sid
    assert [r["statement_date"] for r in repo.list_snapshots(key)] == ["2026-11-27"]
    assert repo.find_snapshot(key, "2027-01-01") is None
    assert [r["snapshot_id"] for r in repo.current_snapshots()] == [sid]
    assert repo.position_fingerprint(key) is not None
    assert q.held_snapshots(repo.conn) == 0
    from portfolio_xray.classifying import rebuild_all

    assert rebuild_all(repo, ctx.classifier)["snapshots"] == 1  # the building one is skipped


def test_a_failed_build_leaves_no_snapshot_behind(tmp_path, monkeypatch):
    from portfolio_xray import cli, importer
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    paths = setup(tmp_path)
    ctx = cli.make_context(paths.root, FixedSalt("s"), lambda t: None)

    def boom(*a, **k):
        raise RuntimeError("build failed")

    monkeypatch.setattr(importer, "build_snapshot", boom)
    rep = import_file(ctx.repo, ctx.accounts, ctx.classifier, WFR)
    assert rep.snapshots[0]["status"] == "failed"
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0


def test_a_held_snapshot_becomes_visible_only_as_held_with_its_review_item(tmp_path):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.sync import run_sync

    paths = setup(tmp_path, WFR)
    ctx = cli.make_context(paths.root, FixedSalt("s"), lambda t: None)
    run_sync(ctx)
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    (paths.inbox / "short.csv").write_text("\n".join(lines[: len(lines) // 4]))
    run_sync(ctx)
    c = ctx.repo.conn
    assert [r[0] for r in c.execute("SELECT status FROM snapshots ORDER BY snapshot_id")] == [
        "active",
        "held",
    ]
    assert len(ctx.repo.list_review_items("open", "drop_guard")) == 1
    assert [
        r[1] for r in c.execute("SELECT snapshot_id, statement_date FROM v_current_snapshots")
    ] == ["2026-11-27"]


_ = (FID, sqlite3, pytest)
