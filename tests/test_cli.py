import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from engine_helpers import free_port, offline_ctx
from portfolio_xray import cli
from portfolio_xray.db.repo import Repo
from portfolio_xray.providers.yfinance_provider import YFinanceProvider  # noqa: F401

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WF = B / "wealthfront/open-tax-lots-2026-11-29.csv"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
runner = CliRunner()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Every CLI test: fixed salt, recorded provider answers, no keychain, no network."""
    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))


def run(tmp_path, *args):
    return runner.invoke(cli.app, [*args, "--data-dir", str(tmp_path)])


def test_import_fidelity_end_to_end(tmp_path):
    r = run(tmp_path, "import", str(FID))
    assert r.exit_code == 0, r.output
    assert "format: fidelity" in r.output and "9 positions, $1,164,341.83" in r.output
    assert "as of 2026-11-29 (file)" in r.output and "9 position(s) unclassified" in r.output
    repo = Repo.open(tmp_path / "portfolio.db")
    assert repo.snapshot_stats(1) == (9, 116434183)
    assert repo.reconciliation_failures(1) == []
    assert len(repo.list_review_items("open", "unclassified")) == 9
    assert "12345" not in "".join(
        str(tuple(r)) for t in ("accounts", "positions", "review_items")
        for r in repo.conn.execute(f"SELECT * FROM {t}")
    )  # fmt: skip


def test_import_twice_is_a_noop_and_force_replaces(tmp_path):
    run(tmp_path, "import", str(FID))
    r = run(tmp_path, "import", str(FID))
    assert "skipped" in r.output and "already imported" in r.output
    r = run(tmp_path, "import", str(FID), "--force")
    assert r.exit_code == 0
    repo = Repo.open(tmp_path / "portfolio.db")
    assert repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    assert len(repo.list_review_items("open", "unclassified")) == 9  # not duplicated


def test_wealthfront_reports_cash_not_included(tmp_path):
    r = run(tmp_path, "import", str(WF))
    assert "99 positions, $134,965.02" in r.output and "cash not included" in r.output


def test_unrecognised_file_fails_and_is_queued(tmp_path):
    bad = tmp_path / "x.csv"
    bad.write_text("foo,bar\n1,2\n")
    r = run(tmp_path, "import", str(bad))
    assert r.exit_code == 1 and "failed" in r.output and "no plugin" in r.output
    repo = Repo.open(tmp_path / "portfolio.db")
    assert len(repo.list_review_items("open", "failed_file")) == 1
    assert repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0


def test_a_bad_file_does_not_block_the_others(tmp_path):
    bad = tmp_path / "x.csv"
    bad.write_text("foo,bar\n")
    r = run(tmp_path, "import", str(bad), str(FID))
    assert r.exit_code == 1 and "9 positions" in r.output


def test_as_of_overrides_and_validates(tmp_path):
    r = run(tmp_path, "import", str(FID), "--as-of", "2026-10-31")
    assert "as of 2026-10-31 (override)" in r.output
    assert run(tmp_path, "import", str(FID), "--as-of", "10/31").exit_code == 2


def test_generic_without_account_waits_for_a_name(tmp_path):
    f = tmp_path / "in.csv"
    f.write_text("description,market_value\nSavings,100.00\n")
    r = run(tmp_path, "import", str(f), "--as-of", "2026-11-01")
    assert "waiting_review" in r.output and "--account-name" in r.output
    r = run(tmp_path, "import", str(f), "--as-of", "2026-11-01", "--account-name", "Joint savings")
    assert r.exit_code == 0 and "1 positions, $100.00" in r.output
    assert "Generic Joint savings" in run(tmp_path, "accounts", "list").output


def test_accounts_name_type_close(tmp_path):
    run(tmp_path, "import", str(FID))
    assert "Unknown type" in run(tmp_path, "accounts", "list").output
    assert run(tmp_path, "accounts", "set-type", "…2345", "401k").exit_code == 0
    assert run(tmp_path, "accounts", "set-type", "…2345", "piggy").exit_code == 2
    out = run(tmp_path, "accounts", "list").output
    assert "401k" in out and "open" in out
    assert run(tmp_path, "accounts", "name", "…2345", "Work 401k").exit_code == 0
    assert run(tmp_path, "accounts", "close", "Work 401k").exit_code == 0
    assert "closed" in run(tmp_path, "accounts", "list").output
    assert run(tmp_path, "accounts", "close", "nope").exit_code == 2


def test_review_list_resolve_dismiss(tmp_path):
    run(tmp_path, "import", str(FID))
    out = run(tmp_path, "review", "list").output
    assert "unclassified" in out and "unknown_account_type" in out
    first = int(out.splitlines()[0].split()[0].lstrip("#"))
    assert "resolved" in run(tmp_path, "review", "resolve", str(first)).output
    assert "dismissed" in run(tmp_path, "review", "dismiss", str(first + 1)).output
    assert run(tmp_path, "review", "resolve", "9999").exit_code == 2
    assert "resolved" in run(tmp_path, "review", "list", "--status", "resolved").output


def test_held_snapshot_confirm_and_discard(tmp_path):
    f = tmp_path / "g.csv"
    rows = "\n".join(f"A{i},FUND {i},{100 + i}.00" for i in range(8))
    f.write_text(f"symbol,description,market_value\n{rows}\n")
    args = ("--account-name", "Test")
    run(tmp_path, "import", str(f), "--as-of", "2026-10-01", *args)
    f.write_text("symbol,description,market_value\nA0,FUND 0,100.00\n")
    r = run(tmp_path, "import", str(f), "--as-of", "2026-11-01", *args)
    assert "HELD" in r.output
    lines = run(tmp_path, "review", "list").output.splitlines()
    item = next(ln for ln in lines if "drop_guard" in ln)
    iid = item.split()[0].lstrip("#")
    assert "confirmed" in run(tmp_path, "review", "resolve", iid).output
    repo = Repo.open(tmp_path / "portfolio.db")
    assert [r["status"] for r in repo.list_snapshots(repo.list_accounts()[0]["account_key"])] == [
        "active", "active",
    ]  # fmt: skip


def test_bad_config_stops_with_a_message(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/config.yaml").write_text("keep_processed: forever\n")
    r = run(tmp_path, "accounts", "list")
    assert r.exit_code == 2 and "config error" in r.output


def test_ui_command_gives_the_web_app_no_data_path(monkeypatch, tmp_path):
    seen = {}

    class Child:
        def __init__(self, cmd, env):
            seen.update(cmd=cmd, env=env)

        def wait(self):
            return 0

        def terminate(self):
            seen["terminated"] = True

    monkeypatch.setattr(cli.subprocess, "Popen", Child)
    monkeypatch.setenv(cli.DATA_DIR_ENV, str(tmp_path))  # even if one is set, the page gets none
    r = runner.invoke(cli.app, ["ui", "--port", "8123"])
    assert r.exit_code == 0 and "8123" in seen["cmd"]
    assert cli.DATA_DIR_ENV not in seen["env"]
