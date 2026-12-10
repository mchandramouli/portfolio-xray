"""Owner-only data (task 3.12): the data folder is 0700; the database, reports and logs 0600."""

import os
import shutil
import stat
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.background import start_processing
from portfolio_xray.paths import INBOX_ENV, DataPaths
from portfolio_xray.sync import backup_database, run_sync
from test_background import run_status, slow_command, wait_for

B = Path(__file__).parent / "fixtures/brokers"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def loose(root: Path) -> list[str]:
    bad = []
    for p in root.rglob("*"):
        if "inbox" in p.parts or "processed" in p.parts or "failed" in p.parts:
            continue  # the user's own statements folder
        want = 0o700 if p.is_dir() else 0o600
        if mode(p) & 0o077:
            bad.append(f"{p.relative_to(root)} {oct(mode(p))} (want {oct(want)})")
    return bad


def test_a_new_data_folder_is_owner_only_even_under_a_loose_umask(tmp_path):
    old = os.umask(0o022)
    try:
        ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), lambda t: None)
        shutil.copy(WFR, ctx.paths.inbox)
        run_sync(ctx)
        backup_database(ctx)
        ctx.repo.close()
    finally:
        os.umask(old)
    root = tmp_path / "data"
    assert mode(root) == 0o700 and mode(root / "reports") == 0o700
    assert mode(root / "portfolio.db") == 0o600
    assert loose(root) == []


def test_tighten_fixes_a_folder_someone_loosened(tmp_path):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    paths.root.chmod(0o755)
    (paths.root / "portfolio.db").write_text("x")
    (paths.root / "portfolio.db").chmod(0o644)
    (paths.reports / "r.log").write_text("x")
    (paths.reports / "r.log").chmod(0o644)
    paths.tighten()
    assert mode(paths.root) == 0o700 and mode(paths.root / "portfolio.db") == 0o600
    assert mode(paths.reports / "r.log") == 0o600


def test_the_background_run_log_and_reports_are_owner_only(tmp_path):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    shutil.copy(WFR, paths.inbox)
    r = start_processing(paths, command=slow_command(0))
    wait_for(lambda: run_status(paths, r.run_id) == "done", 60)
    paths.tighten()
    assert loose(paths.root) == []
    assert any(p.name.startswith("sync-run-") for p in paths.reports.iterdir())
