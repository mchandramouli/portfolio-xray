"""Phase 1b end to end: all sample files with the example 401(k) overrides. Offline."""

import json
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.config import load_overrides
from portfolio_xray.importer import import_file
from portfolio_xray.ui import queries as q

ROOT = Path(__file__).parent
B = ROOT / "fixtures/brokers"
RECORDED = json.loads((ROOT / "fixtures/yfinance/holdings.json").read_text())
EXAMPLE = ROOT.parent / "config/overrides.401k.example.yaml"
FILES = {
    "fidelity": (B / "fidelity/Portfolio_Positions_Nov-29-2026.csv", 116434183),
    "wealthscape": (B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv", 945482805),
    "wealthfront": (B / "wealthfront/open-tax-lots-2026-11-29.csv", 13496502),
    "wellsfargo": (B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls", 22849313),
}
GRAND_TOTAL = sum(v[1] for v in FILES.values())


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    c = cli.make_context(tmp_path_factory.mktemp("e2e1b"), FixedSalt("e2e"), RECORDED.get)
    c.classifier.overrides = load_overrides(EXAMPLE)
    for name, (path, _) in FILES.items():
        assert import_file(c.repo, c.accounts, c.classifier, path).status == "imported", name
    return c


def share(df, method=None, estimate=False) -> float:
    col = df["estimate"] == 1 if estimate else df["method"] == method
    return round(100 * int(df.loc[col, "value_cents"].sum()) / int(df["value_cents"].sum()), 1)


def test_totals_and_reconciliation_hold(ctx):
    got = ctx.repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    assert got == GRAND_TOTAL
    for (sid,) in ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots").fetchall():
        assert ctx.repo.reconciliation_failures(sid) == []


def test_only_the_target_date_fund_and_two_wealthscape_funds_stay_unclassified(ctx):
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    why = q.unclassified_reasons(conn)
    assert sorted(why["holding"]) == ["BTC LPATH IDX 2030 M", "DVHIX", "ORNYX"]
    fid = why[why["holding"] == "BTC LPATH IDX 2030 M"].iloc[0]
    assert "look-through" in fid["reason"] and fid["value_cents"] > 0


def test_unclassified_share_per_file(ctx, capsys):
    """Prints the share per sample file; the Phase 1b summary quotes it."""
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    df = q.load_exposures(conn)
    out = {i: share(df[df["institution"] == i], "unclassified") for i in FILES}
    out["all"] = share(df, "unclassified")
    est = share(df, estimate=True)
    with capsys.disabled():
        print("\nUNCLASSIFIED SHARE % (1b):", out, "| ESTIMATE SHARE %:", est)
    assert 0 < out["fidelity"] < 15  # only the 2030 target-date fund
    assert out["wealthscape"] == 3.8 and out["wealthfront"] == 0.0 and out["wellsfargo"] == 0.0
    assert out["all"] < 5 and est > 0
