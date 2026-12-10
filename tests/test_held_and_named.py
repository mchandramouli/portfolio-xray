"""Held files and files needing a name (task 3.7c)."""

import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.background import start_processing
from portfolio_xray.paths import INBOX_ENV, DataPaths
from portfolio_xray.progress import DbSink, scrub
from portfolio_xray.sync import HELD_DROP, NEEDS_NAME, run_sync
from test_background import reader, run_status, slow_command, stop, wait_for

B = Path(__file__).parent / "fixtures/brokers"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
NONUM = B / "generic/no_account_number.csv"
AMOUNT = re.compile(r"\d\.\d")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def make(tmp_path):
    return cli.make_context(tmp_path / "data", FixedSalt("s"), lambda t: None)


def truncated(ctx):
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    (ctx.paths.inbox / "short.csv").write_text("\n".join(lines[: len(lines) // 4]))


def progress_text(paths):
    c = sqlite3.connect(paths.db)
    parts = [
        str(tuple(r))
        for t in ("sync_files", "sync_activity", "sync_runs")
        for r in c.execute(f"SELECT * FROM {t}")
    ]  # noqa: S608
    return "\n".join(parts)


def test_a_truncated_statement_is_held_and_its_file_is_finished(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    truncated(ctx)
    r1 = run_sync(ctx, sink=DbSink(ctx.paths.db))
    assert [(f["name"], f["status"], f["detail"]) for f in r1["files"]] == [
        ("short.csv", "held", HELD_DROP)
    ]
    assert (ctx.paths.processed / "short.csv").exists() and not (
        ctx.paths.inbox / "short.csv"
    ).exists()
    assert (
        ctx.repo.get_import_file(
            __import__("portfolio_xray.importer", fromlist=["file_hash"]).file_hash(
                ctx.paths.processed / "short.csv"
            )
        )["status"]
        == "processed"
    )
    held = ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots WHERE status='held'").fetchall()
    r2 = run_sync(ctx)
    assert r2["files"] == [] and r2["accounts"] == []
    assert (
        ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots WHERE status='held'").fetchall()
        == held
    )
    assert len(ctx.repo.list_review_items("open", "drop_guard")) == 1


def test_a_value_drop_hold_leaves_no_amount_in_progress_or_the_log(tmp_path):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    shutil.copy(WFR, paths.inbox)
    r = start_processing(paths, command=slow_command(0))
    wait_for(lambda: run_status(paths, r.run_id) == "done", 60)
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    import csv
    import io

    rows = list(csv.reader(io.StringIO("\n".join(lines[1:]))))
    for row in rows[1:]:
        row[5] = "1.00"  # market value: every lot kept, the total collapses
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    small = lines[0] + "\n" + out.getvalue()
    (paths.inbox / "drop.csv").write_text(small)
    r2 = start_processing(paths, command=slow_command(0))
    try:
        wait_for(lambda: run_status(paths, r2.run_id) == "done", 60)
    finally:
        stop(paths, r2.run_id)
    c = reader(paths)
    status, detail = c.execute(
        "SELECT status, detail FROM sync_files WHERE run_id=?", (r2.run_id,)
    ).fetchone()
    assert (status, detail) == ("held", HELD_DROP)
    ref = c.execute(
        "SELECT ref FROM review_items WHERE kind='drop_guard' AND status='open'"
    ).fetchone()[0]
    assert "total value fell" in ref and AMOUNT.search(ref)  # the amounts live in the review item
    assert not AMOUNT.search(progress_text(paths))
    for log in paths.reports.glob("sync-run-*.log"):
        assert not AMOUNT.search(log.read_text()), log.name


def test_the_hold_reason_with_amounts_is_scrubbed_if_it_ever_reaches_the_sink():
    assert (
        scrub("total value fell from 1,234.56 to 12.30")
        == "total value fell from [amount] to [amount]"
    )
    assert scrub("fell from $9,999.00") == "fell from [amount]"
    assert scrub("position count fell from 99 to 4") == "position count fell from 99 to 4"


def test_a_file_needing_a_name_stays_and_is_listed_every_run(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(NONUM, ctx.paths.inbox)
    for _ in range(3):
        rep = run_sync(ctx, sink=DbSink(ctx.paths.db))
        assert [(f["name"], f["status"], f["detail"]) for f in rep["files"]] == [
            (NONUM.name, "held", NEEDS_NAME)
        ]
        assert (ctx.paths.inbox / NONUM.name).exists()
    assert len(ctx.repo.list_review_items("open", "unnamed_account")) == 1
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 0
    assert list(ctx.paths.processed.iterdir()) == []


def test_once_named_the_file_imports_and_moves(tmp_path):
    from portfolio_xray.importer import import_file

    ctx = make(tmp_path)
    shutil.copy(NONUM, ctx.paths.inbox)
    run_sync(ctx)
    rep = import_file(
        ctx.repo, ctx.accounts, ctx.classifier, ctx.paths.inbox / NONUM.name, account_name="Savings"
    )
    assert rep.status == "imported"
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1


def test_the_no_account_fixture_holds_no_account_number():
    text = NONUM.read_text()
    assert not re.search(r"\d{5,}", text) and "@" not in text
