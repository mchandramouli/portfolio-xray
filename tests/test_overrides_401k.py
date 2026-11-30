"""The example 401(k) overrides on the Fidelity sample: eight of nine plan funds classify."""

import json
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.config import load_overrides
from portfolio_xray.importer import import_file

ROOT = Path(__file__).parent
RECORDED = json.loads((ROOT / "fixtures/yfinance/holdings.json").read_text())
FID = ROOT / "fixtures/brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv"
EXAMPLE = ROOT.parent / "config/overrides.401k.example.yaml"


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    c = cli.make_context(tmp_path_factory.mktemp("o401k"), FixedSalt("t"), RECORDED.get)
    c.classifier.overrides = load_overrides(EXAMPLE)
    c.report = import_file(c.repo, c.accounts, c.classifier, FID)
    return c


def test_eight_of_nine_classify_and_only_the_target_date_fund_stays_out(ctx):
    rows = ctx.repo.conn.execute(
        "SELECT p.description, p.market_value_cents, "
        " SUM(CASE WHEN e.method = 'unclassified' THEN e.value_cents ELSE 0 END) AS unc, "
        " MAX(e.note) AS note "
        "FROM positions p JOIN exposures e USING (position_id) GROUP BY p.position_id"
    ).fetchall()
    assert len(rows) == 9
    out = [r for r in rows if r["unc"]]
    assert [r["description"] for r in out] == ["BTC LPATH IDX 2030 M"]
    assert out[0]["unc"] == out[0]["market_value_cents"]  # full value, not dropped
    assert "needs look-through" in out[0]["note"] or "mixes US" in out[0]["note"]
    reasons = [i["ref"] for i in ctx.repo.list_review_items("open", "unclassified")]
    assert len(reasons) == 1 and "LINIX" in reasons[0] and "look-through" in reasons[0]


def test_totals_still_reconcile(ctx):
    sid = ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots").fetchone()[0]
    assert ctx.repo.reconciliation_failures(sid) == []
    total = ctx.repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    assert total == 116434183


def test_estimates_are_marked_and_confirmed_are_not(ctx):
    rows = ctx.repo.conn.execute(
        "SELECT p.description, MAX(e.estimate) AS est FROM positions p "
        "JOIN exposures e USING (position_id) GROUP BY p.position_id"
    ).fetchall()
    est = {r["description"] for r in rows if r["est"]}
    assert "PIMCO TOTAL RETURN" in est and "SMID CAP GROWTH ACCT" in est
    assert not est & {"VANG 500 INDEX TRUST", "VANG RUS 1000 VAL TR", "STABLE VALUE ACCOUNT"}
