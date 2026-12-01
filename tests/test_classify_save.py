"""Manual classification: overrides file writes, reclassify without re-import, CLI."""

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from engine_helpers import free_port, offline_ctx
from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.classify.overrides_file import HEADER, entry_dict, save_entry
from portfolio_xray.classifying import holding_key, save_and_reclassify
from portfolio_xray.config import ConfigError, load_overrides
from portfolio_xray.importer import import_file

ROOT = Path(__file__).parent
RECORDED = json.loads((ROOT / "fixtures/yfinance/holdings.json").read_text())
FID = ROOT / "fixtures/brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv"
runner = CliRunner()


# --- the file ---------------------------------------------------------------------------
def test_save_creates_the_file_with_a_comment_warning_on_line_one(tmp_path):
    p = tmp_path / "config" / "overrides.yaml"
    save_entry(p, entry_dict("symbol", "ABC", proxy="voo"))
    assert p.read_text().startswith(HEADER) and "not kept" in p.read_text().splitlines()[0]
    assert load_overrides(p).find("ABC", None, None).proxy == "VOO"


def test_other_entries_and_aliases_survive_and_a_match_is_replaced(tmp_path):
    p = tmp_path / "o.yaml"
    p.write_text(
        "# my notes\noverrides:\n"
        "  - {match: {symbol: AAA}, proxy: VOO, status: estimate}\n"
        "  - {match: {description: Some Fund}, rows: [{asset_class: Cash}]}\n"
        "aliases: {BRKB: BRK-B}\n"
    )
    save_entry(p, entry_dict("symbol", "aaa", proxy="VTI"))  # same match, case-insensitive
    data = yaml.safe_load(p.read_text())
    assert data["aliases"] == {"BRKB": "BRK-B"}
    assert [e["match"] for e in data["overrides"]] == [
        {"description": "Some Fund"},
        {"symbol": "aaa"},
    ]
    assert load_overrides(p).find("AAA", None, None).proxy == "VTI"


def test_invalid_entry_or_file_writes_nothing(tmp_path):
    p = tmp_path / "o.yaml"
    p.write_text("overrides: [{match: {symbol: A}, proxy: VOO}]\n")
    before = p.read_text()
    with pytest.raises(ConfigError):
        save_entry(p, {"match": {"symbol": "B"}})  # neither proxy nor rows
    with pytest.raises(ConfigError):
        save_entry(p, entry_dict("symbol", "B", rows=[{"asset_class": "Nope"}]))
    p.write_text("overrides: 5\n")
    with pytest.raises(ConfigError):
        save_entry(p, entry_dict("symbol", "B", proxy="VOO"))
    assert p.read_text() == "overrides: 5\n" and before
    assert [x.name for x in tmp_path.iterdir()] == ["o.yaml"]  # no temp file left


def test_empty_row_fields_are_left_out():
    e = entry_dict("symbol", "A", rows=[{"asset_class": "Cash", "region": "", "cap": None}])
    assert e["rows"] == [{"asset_class": "Cash"}] and e["status"] == "confirmed"


def test_holding_key_prefers_symbol_then_cusip():
    assert holding_key("A", "C", "D") == ("symbol", "A")
    assert holding_key(None, "C", "D") == ("cusip", "C")
    assert holding_key(None, None, "D") == ("description", "D")


# --- reclassify without re-import --------------------------------------------------------
@pytest.fixture
def ctx(tmp_path):
    c = cli.make_context(tmp_path, FixedSalt("t"), RECORDED.get)
    import_file(c.repo, c.accounts, c.classifier, FID)
    return c


def unclassified(c):
    return {
        r[0]
        for r in c.repo.conn.execute(
            "SELECT DISTINCT p.description FROM exposures e JOIN positions p USING (position_id) "
            "WHERE e.method = 'unclassified'"
        )
    }


def test_save_reclassifies_at_once_and_closes_the_review_item(ctx):
    assert "PIMCO TOTAL RETURN" in unclassified(ctx)
    n_items = len(ctx.repo.list_review_items("open", "unclassified"))
    path = ctx.data_dir / "config" / "overrides.yaml"
    res = save_and_reclassify(
        ctx.repo, ctx.classifier, path, "description", "PIMCO TOTAL RETURN",
        proxy="PTTRX", status="estimate",
    )  # fmt: skip
    assert res.snapshots == 1 and not res.still_unclassified
    assert "PIMCO TOTAL RETURN" not in unclassified(ctx)
    assert len(ctx.repo.list_review_items("open", "unclassified")) == n_items - 1
    assert ctx.repo.reconciliation_failures(1) == []
    est = ctx.repo.conn.execute(
        "SELECT SUM(e.estimate) > 0 FROM exposures e JOIN positions p USING (position_id) "
        "WHERE p.description = 'PIMCO TOTAL RETURN'"
    ).fetchone()[0]
    assert est == 1
    assert (
        ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    )  # no re-import


def test_a_proxy_that_cannot_classify_stays_unclassified_with_the_reason(ctx):
    path = ctx.data_dir / "config" / "overrides.yaml"
    res = save_and_reclassify(
        ctx.repo, ctx.classifier, path, "description", "PIMCO TOTAL RETURN", proxy="NOSUCH"
    )
    assert res.still_unclassified and "NOSUCH" in res.reason


def test_rows_entry_with_weights(ctx):
    path = ctx.data_dir / "config" / "overrides.yaml"
    save_and_reclassify(
        ctx.repo, ctx.classifier, path, "description", "STABLE VALUE ACCOUNT",
        rows=[{"asset_class": "Cash", "weight": 3}, {"asset_class": "US Bonds", "weight": 1}],
    )  # fmt: skip
    rows = dict(
        ctx.repo.conn.execute(
            "SELECT e.asset_class, e.value_cents FROM exposures e JOIN positions p "
            "USING (position_id) WHERE p.description = 'STABLE VALUE ACCOUNT'"
        ).fetchall()
    )
    assert rows["Cash"] == 3 * rows["US Bonds"] or abs(rows["Cash"] - 3 * rows["US Bonds"]) <= 3


def test_entry_applies_to_a_later_statement(ctx, tmp_path):
    path = ctx.data_dir / "config" / "overrides.yaml"
    save_and_reclassify(
        ctx.repo, ctx.classifier, path, "description", "PIMCO TOTAL RETURN", proxy="PTTRX"
    )
    later = tmp_path / "Portfolio_Positions_Dec-31-2026.csv"
    later.write_bytes(FID.read_bytes().replace(b"Nov-29-2026", b"Dec-31-2026"))
    assert import_file(ctx.repo, ctx.accounts, ctx.classifier, later).status == "imported"
    sid = ctx.repo.conn.execute("SELECT MAX(snapshot_id) FROM snapshots").fetchone()[0]
    assert sid == 2
    methods = {
        r[0]
        for r in ctx.repo.conn.execute(
            "SELECT e.method FROM exposures e JOIN positions p USING (position_id) "
            "WHERE e.snapshot_id = 2 AND p.description = 'PIMCO TOTAL RETURN'"
        )
    }
    assert methods == {"proxy"}


# --- CLI -------------------------------------------------------------------------------------
@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))


def run(tmp_path, *args):
    return runner.invoke(cli.app, [*args, "--data-dir", str(tmp_path)])


def test_cli_list_then_set(tmp_path, offline):
    assert run(tmp_path, "import", str(FID)).exit_code == 0
    r = run(tmp_path, "classify", "list")
    assert r.exit_code == 0 and "PIMCO TOTAL RETURN" in r.output and "9 holding(s)" in r.output
    r = run(tmp_path, "classify", "set", "--description", "PIMCO TOTAL RETURN", "--proxy", "PTTRX",
            "--status", "estimate")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "1 snapshot(s) reclassified" in r.output
    r = run(tmp_path, "classify", "list")
    assert "PIMCO TOTAL RETURN" not in r.output and "8 holding(s)" in r.output
    saved = yaml.safe_load((tmp_path / "config" / "overrides.yaml").read_text())
    assert saved["overrides"][0]["status"] == "estimate"


def test_cli_set_with_rows_and_bad_input(tmp_path, offline):
    run(tmp_path, "import", str(FID))
    r = run(
        tmp_path, "classify", "set", "--description", "STABLE VALUE ACCOUNT",
        "--row", "asset_class=Cash,weight=0.5", "--row", "asset_class=US Bonds,weight=0.5",
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    for args in (
        ["--proxy", "VOO"],  # no match given
        ["--description", "X"],  # neither proxy nor rows
        ["--description", "X", "--proxy", "VOO", "--row", "asset_class=Cash"],  # both
        ["--description", "X", "--row", "asset_class=Nope"],  # invalid class
    ):
        r = run(tmp_path, "classify", "set", *args)
        assert r.exit_code == 2, args
