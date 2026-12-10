"""sync: inbox scan, import, processed/failed, report, backup. Offline, recorded provider."""

import json
import os
import shutil
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sync import (
    apply_keep_processed,
    backup_database,
    run_sync,
    scan_inbox,
)

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


def make(tmp_path):
    return cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get)


def drop(ctx, *files, as_name=None):
    for f in files:
        shutil.copy(f, ctx.paths.inbox / (as_name or f.name))


def db_state(ctx):
    ctx.repo.conn.commit()
    return {
        t: ctx.repo.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608
        for t in ("accounts", "snapshots", "positions", "exposures", "review_items", "import_files")
    }


def test_scan_lists_files_with_size_and_detected_brokerage(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID, WFR)
    (ctx.paths.inbox / "notes.txt").write_text("not a statement")
    (ctx.paths.inbox / "big.csv.part").write_text("half downloaded")
    (ctx.paths.inbox / ".hidden").write_text("x")
    got = {f.name: f for f in scan_inbox(ctx.paths)}
    assert set(got) == {FID.name, WFR.name, "notes.txt"}
    assert got[FID.name].source_id == "fidelity" and got[WFR.name].source_id == "wealthfront"
    assert got["notes.txt"].source_id is None and got[FID.name].size == FID.stat().st_size


def test_sync_imports_moves_and_reports(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID, WFR)
    rep = run_sync(ctx)
    assert {f["name"]: f["status"] for f in rep["files"]} == {FID.name: "done", WFR.name: "done"}
    assert sorted(p.name for p in ctx.paths.processed.iterdir()) == sorted([FID.name, WFR.name])
    assert list(ctx.paths.inbox.iterdir()) == []
    by = {a["file"]: a for a in rep["accounts"]}
    assert by[FID.name]["total_cents"] == 116434183 and by[WFR.name]["total_cents"] == 13496502
    assert by[FID.name]["previous_cents"] is None and rep["new_securities"]["count"] > 0
    assert rep["new_review_items"].get("unclassified", 0) >= 1
    assert rep["open_review_items"] == len(ctx.repo.list_review_items("open"))
    saved = json.loads((ctx.paths.reports / rep["report_file"]).read_text())
    assert saved["run_id"] == rep["run_id"]
    row = ctx.repo.get_sync_run(rep["run_id"])
    assert row["status"] == "done" and json.loads(row["report"])["run_id"] == rep["run_id"]
    runs = {r[0] for r in ctx.repo.conn.execute("SELECT DISTINCT run_id FROM snapshots")}
    assert runs == {rep["run_id"]}  # every snapshot names the run that wrote it


def test_running_twice_with_nothing_new_changes_nothing(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID, WFR)
    run_sync(ctx)
    before = db_state(ctx)
    rep = run_sync(ctx)
    assert rep["files"] == [] and rep["accounts"] == []
    assert db_state(ctx) == before


def test_the_same_content_dropped_again_is_recognised_by_hash(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID)
    run_sync(ctx)
    before = db_state(ctx)
    drop(ctx, FID, as_name="renamed copy.csv")
    rep = run_sync(ctx)
    assert [f["status"] for f in rep["files"]] == ["done"] and rep["accounts"] == []
    assert db_state(ctx) == before
    assert sorted(p.name for p in ctx.paths.processed.iterdir()) == [
        "Portfolio_Positions_Nov-29-2026.csv",
        "renamed copy.csv",
    ]


def test_a_failed_file_does_not_block_the_others(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID, WFR)
    (ctx.paths.inbox / "garbage.csv").write_text("this,is,not\na,statement,at all\n")
    rep = run_sync(ctx)
    st = {f["name"]: f["status"] for f in rep["files"]}
    assert st == {FID.name: "done", WFR.name: "done", "garbage.csv": "failed"}
    assert [p.name for p in ctx.paths.failed.iterdir()] == ["garbage.csv"]
    assert rep["new_review_items"]["failed_file"] == 1
    assert len(rep["accounts"]) == 2


def test_an_exception_inside_one_import_fails_that_file_only(tmp_path, monkeypatch):
    ctx = make(tmp_path)
    drop(ctx, FID, WFR)
    from portfolio_xray import sync as sync_mod

    real = sync_mod.import_file

    def flaky(repo, accounts, clf, path, **kw):
        if path.name == FID.name:
            raise RuntimeError("boom with detail the user should not need")
        return real(repo, accounts, clf, path, **kw)

    monkeypatch.setattr(sync_mod, "import_file", flaky)
    rep = run_sync(ctx)
    st = {f["name"]: f["status"] for f in rep["files"]}
    assert st == {FID.name: "failed", WFR.name: "done"}
    assert (ctx.paths.failed / FID.name).exists() and (ctx.paths.processed / WFR.name).exists()


def test_a_file_needing_an_account_name_stays_in_the_inbox_as_held(tmp_path):
    ctx = make(tmp_path)
    nameless = tmp_path / "nameless.csv"
    nameless.write_text("Symbol,Description,Quantity,Price,Market Value\nSPY,SPDR,1,100,100\n")
    drop(ctx, nameless)
    rep = run_sync(ctx)
    # either the generic template does not match (failed) or it needs a name (held); never lost
    (f,) = rep["files"]
    assert f["status"] in ("held", "failed")
    where = ctx.paths.inbox if f["status"] == "held" else ctx.paths.failed
    assert (where / "nameless.csv").exists()


def test_a_value_change_is_reported_against_the_previous_snapshot(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, WFR)
    run_sync(ctx)
    text = WFR.read_text().splitlines()
    first = text[0].replace("11/27/2026", "12/04/2026")
    changed = "\n".join([first, *text[1:]])  # same lots, a later date
    (ctx.paths.inbox / "later.csv").write_text(changed)
    rep = run_sync(ctx)
    (a,) = rep["accounts"]
    assert a["previous_cents"] == 13496502 and a["change_cents"] == 0
    assert a["statement_date"] == "2026-12-04"


def test_keep_processed_rules(tmp_path):
    ctx = make(tmp_path)
    old, new = ctx.paths.processed / "old.csv", ctx.paths.processed / "new.csv"
    old.write_text("x")
    new.write_text("x")
    long_ago = time.time() - 120 * 86400
    os.utime(old, (long_ago, long_ago))
    assert apply_keep_processed(ctx.paths, "all") == 0 and old.exists()
    assert apply_keep_processed(ctx.paths, "90d") == 1 and not old.exists() and new.exists()
    (ctx.paths.failed / "bad.csv").write_text("x")
    assert apply_keep_processed(ctx.paths, "none") == 1 and not new.exists()
    assert (ctx.paths.failed / "bad.csv").exists()  # failed files are never deleted


def test_keep_processed_none_deletes_after_a_good_import(tmp_path):
    ctx = make(tmp_path)
    object.__setattr__(ctx.accounts.config, "keep_processed", "none")
    drop(ctx, WFR)
    run_sync(ctx)
    assert list(ctx.paths.processed.iterdir()) == [] and list(ctx.paths.inbox.iterdir()) == []


def test_an_interrupted_import_is_retried_not_skipped(tmp_path, monkeypatch):
    ctx = make(tmp_path)
    drop(ctx, WFR)
    from portfolio_xray import importer

    def die(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(importer, "build_snapshot", die)
    with pytest.raises(KeyboardInterrupt):
        run_sync(ctx)
    monkeypatch.undo()
    assert (ctx.paths.inbox / WFR.name).exists()
    assert ctx.repo.conn.execute("SELECT status FROM import_files").fetchone()[0] == "importing"
    ctx2 = make(tmp_path)
    rep = run_sync(ctx2)
    assert [f["status"] for f in rep["files"]] == ["done"]
    assert len(rep["accounts"]) == 1 and rep["accounts"][0]["total_cents"] == 13496502
    assert ctx2.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1


def test_stale_cache_entries_are_refreshed_and_current_ones_are_not(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, WFR)
    run_sync(ctx)
    first = RECORDED.get
    calls = []
    inner = ctx.classifier.provider.inner
    real_fund, real_sec = inner.fund, inner.security
    inner.fund = lambda t: (calls.append(("fund", t)), real_fund(t))[1]
    inner.security = lambda t: (calls.append(("sec", t)), real_sec(t))[1]
    assert first is not None
    rep = run_sync(ctx)
    assert calls == [] and rep["refreshed"] == {"funds": 0, "securities": 0, "filings": 0}
    old = (datetime.now(UTC) - timedelta(days=120)).isoformat(timespec="seconds")
    ctx.repo.conn.execute("UPDATE fund_profiles SET fetched_at = ?", (old,))
    ctx.repo.conn.execute(
        "UPDATE securities SET fetched_at = ? WHERE security_id = 'TICKER:AAPL'", (old,)
    )
    ctx.repo.conn.commit()
    rep = run_sync(ctx)
    assert rep["refreshed"]["funds"] >= 1 and any(k == "fund" for k, _ in calls)
    assert rep["refreshed"]["securities"] >= 1
    assert ctx.repo.reconciliation_failures(1) == []
    calls.clear()
    assert run_sync(ctx)["refreshed"]["funds"] == 0 and calls == []  # fresh again


def test_backup_is_a_dated_consistent_copy(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID)
    run_sync(ctx)
    path = backup_database(ctx)
    assert path.parent == ctx.paths.backups and path.name.startswith("portfolio-")
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    copy = sqlite3.connect(path)
    assert copy.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 9
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    second = backup_database(ctx)
    assert second != path and second.exists()  # never overwrites


def test_the_report_holds_no_account_number_and_no_contact(tmp_path):
    ctx = make(tmp_path)
    drop(ctx, FID)
    rep = run_sync(ctx)
    text = (ctx.paths.reports / rep["report_file"]).read_text()
    assert "12345" not in text and "@" not in text


def test_cli_sync_and_backup(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from engine_helpers import free_port, offline_ctx

    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))
    runner = CliRunner()
    ctx = make(tmp_path)
    drop(ctx, FID)
    ctx.repo.close()
    r = runner.invoke(cli.app, ["sync", "--data-dir", str(tmp_path / "data")])
    assert r.exit_code == 0, r.output
    assert f"{FID.name}: done" in r.output and "report: sync-" in r.output
    r = runner.invoke(cli.app, ["sync", "--data-dir", str(tmp_path / "data")])
    assert r.exit_code == 0 and "0 new security" in r.output
    r = runner.invoke(cli.app, ["backup", "--data-dir", str(tmp_path / "data")])
    assert r.exit_code == 0 and "backup written: portfolio-" in r.output
