"""End to end: all sample files -> snapshots -> exposures -> queries. Offline."""

import json
from datetime import date
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.importer import import_file
from portfolio_xray.ui import queries as q

B = Path(__file__).parent / "fixtures/brokers"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())

FILES = {
    "fidelity": (B / "fidelity/Portfolio_Positions_Nov-29-2026.csv", 116434183, 1, 9),
    "wealthscape": (
        B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv", 945482805, 8, 206,
    ),
    "wealthfront": (B / "wealthfront/open-tax-lots-2026-11-29.csv", 13496502, 1, 99),
    "wellsfargo": (B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls", 22849313, 1, 6),
}  # fmt: skip
GRAND_TOTAL = sum(v[1] for v in FILES.values())


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    c = cli.make_context(tmp_path_factory.mktemp("e2e"), FixedSalt("e2e"), RECORDED.get)
    c.reports = {
        name: import_file(c.repo, c.accounts, c.classifier, p[0]) for name, p in FILES.items()
    }
    return c


def test_every_file_imports(ctx):
    assert {n: r.status for n, r in ctx.reports.items()} == dict.fromkeys(FILES, "imported")


@pytest.mark.parametrize("name", FILES)
def test_totals_equal_the_sample_totals(ctx, name):
    _, total, accounts, positions = FILES[name]
    snaps = [s for s in ctx.reports[name].snapshots if "total_cents" in s]
    assert len(snaps) == accounts
    assert sum(s["total_cents"] for s in snaps) == total
    assert sum(s["positions"] for s in snaps) == positions


def test_every_position_reconciles_to_the_cent(ctx):
    for snap in ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots"):
        assert ctx.repo.reconciliation_failures(snap[0]) == []
    n = ctx.repo.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
    assert n == 9 + 206 + 99 + 6
    # nothing dropped: every position with a value has at least one exposure row
    orphans = ctx.repo.conn.execute(
        "SELECT COUNT(*) FROM positions p WHERE market_value_cents IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM exposures e WHERE e.position_id = p.position_id)"
    ).fetchone()[0]
    assert orphans == 0


def test_exposures_total_equals_positions_total(ctx):
    got = ctx.repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    assert got == GRAND_TOTAL


def test_queries_see_the_same_total_and_the_drill_sums(ctx):
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    df = q.load_exposures(conn)
    assert int(df["value_cents"].sum()) == GRAND_TOTAL
    top = q.level_children(df, [])
    assert int(top["value_cents"].sum()) == GRAND_TOTAL
    for value in top["asset_class"]:
        sub = q.level_children(df, [value])
        assert int(sub["value_cents"].sum()) == int(
            top.set_index("asset_class").loc[value, "value_cents"]
        )


def test_accounts_and_statement_dates(ctx):
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    a = q.account_table(conn)
    assert len(a) == 11 and set(a["institution"]) == {
        "fidelity", "wealthscape", "wealthfront", "wellsfargo",
    }  # fmt: skip
    by = a.groupby("institution")["statement_date"].first().to_dict()
    assert by["fidelity"] == "2026-11-29" and by["wealthscape"] == "2026-11-29"
    assert by["wealthfront"] == "2026-11-27" and by["wellsfargo"] == "2026-11-27"
    assert (a["status"] == "active").all()
    assert (a.loc[a["institution"] == "wealthfront", "cash_included"] == 0).all()


def test_no_clear_account_number_anywhere_in_the_database(ctx):
    dump = []
    for t in ("accounts", "positions", "review_items", "snapshots", "import_files"):
        dump += [str(tuple(r)) for r in ctx.repo.conn.execute(f"SELECT * FROM {t}")]
    blob = " ".join(dump)
    # Wealthfront gives only four characters, so its last-four label is the whole id (allowed).
    for clear in ("12345", "TSA-100685", "TSA-100137", "TSB-100959"):
        assert clear not in blob


def test_unclassified_holdings_are_kept_at_full_value_and_explained(ctx):
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    why = q.unclassified_reasons(conn)
    assert why["reason"].notna().all() and (why["value_cents"] > 0).all()
    plan_funds = why[why["account"].str.startswith("Fidelity")]
    assert len(plan_funds) == 9  # all nine 401(k) plan funds wait for a proxy or override
    assert int(plan_funds["value_cents"].sum()) == 116434183


def test_reimporting_everything_changes_nothing(ctx):
    before = ctx.repo.conn.execute("SELECT COUNT(*), SUM(value_cents) FROM exposures").fetchone()
    for p in FILES.values():
        assert import_file(ctx.repo, ctx.accounts, ctx.classifier, p[0]).status == "skipped"
    after = ctx.repo.conn.execute("SELECT COUNT(*), SUM(value_cents) FROM exposures").fetchone()
    assert tuple(before) == tuple(after)


def test_report_unclassified_share_per_file(ctx, capsys):
    """Prints the share per sample file; the Phase 1 summary quotes it."""
    conn = q.connect_readonly(ctx.data_dir / "portfolio.db")
    df = q.load_exposures(conn)
    out = {}
    for inst in ("fidelity", "wealthscape", "wealthfront", "wellsfargo"):
        sub = df[df["institution"] == inst]
        unc = int(sub.loc[sub["method"] == "unclassified", "value_cents"].sum())
        out[inst] = round(100 * unc / int(sub["value_cents"].sum()), 1)
    unc_all = int(df.loc[df["method"] == "unclassified", "value_cents"].sum())
    out["all"] = round(100 * unc_all / int(df["value_cents"].sum()), 1)
    with capsys.disabled():
        print("\nUNCLASSIFIED SHARE %:", out)
    assert out["fidelity"] == 100.0
    assert 0 <= out["all"] < 100
    assert date.today()
