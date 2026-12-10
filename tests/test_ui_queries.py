import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

import old_queries as q

B = Path(__file__).parent / "fixtures/brokers"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


def frame(rows):
    cols = ["asset_class", "region", "cap", "style", "sector", "underlying_name", "source_holding"]
    return pd.DataFrame(
        [{**dict.fromkeys(cols, "Unknown"), "method": "heuristic", **r} for r in rows]
    )


DF = frame(
    [
        dict(asset_class="US Equity", region="US", cap="Large", style="Blend", sector="Technology",
             underlying_name="Apple", source_holding="VTI", value_cents=600),
        dict(asset_class="US Equity", region="US", cap="Large", style="Blend", sector="Energy",
             underlying_name="Exxon", source_holding="VTI", value_cents=300),
        dict(asset_class="US Equity", region="US", cap="Mid", style="Growth", sector="Energy",
             underlying_name="Mid Co", source_holding="VO", value_cents=100),
        dict(asset_class="US Bonds", region="US", underlying_name="Fund", source_holding="BND",
             value_cents=500),
        dict(asset_class="Cash", underlying_name="Sweep", source_holding="SPAXX", value_cents=200),
        dict(asset_class="Other", underlying_name="Margin", source_holding="X", value_cents=-50),
    ]
)  # fmt: skip


def test_children_sum_to_parent_at_every_level():
    path = []
    for _ in range(4):
        kids = q.level_children(DF, path)
        assert kids["value_cents"].sum() == q.apply_path(DF, path)["value_cents"].sum()
        path = q.drill_down(DF, path, kids.iloc[0, 0])


def test_children_sorted_largest_first_negatives_last():
    kids = q.level_children(DF, [])
    assert list(kids["asset_class"]) == ["US Equity", "US Bonds", "Cash", "Other"]
    assert kids.iloc[-1]["value_cents"] == -50


def test_levels_with_only_unknown_are_skipped():
    # bonds: region US, then cap/style/sector are all Unknown, so land on the underlying level
    path = q.drill_down(DF, [], "US Bonds")
    assert path == ["US Bonds"]  # region has a real value; stop there
    path = q.drill_down(DF, path, "US")
    assert path == ["US Bonds", "US", "Unknown", "Unknown", "Unknown"]
    assert q.next_level(DF, path) == "underlying_name"
    # cash: region is already Unknown, so everything through sector is skipped at once
    cash = q.drill_down(DF, [], "Cash")
    assert cash == ["Cash", "Unknown", "Unknown", "Unknown", "Unknown"]
    assert q.next_level(DF, cash) == "underlying_name"


def test_a_level_with_unknown_and_real_values_is_not_skipped():
    mixed = frame(
        [dict(asset_class="A", region="US", cap="Large", value_cents=1),
         dict(asset_class="A", region="US", cap="Unknown", value_cents=1)]
    )  # fmt: skip
    assert q.drill_down(mixed, [], "A") == ["A"]
    assert q.effective_path(mixed, ["A", "US"]) == ["A", "US"]


def test_breadcrumb_hides_skipped_unknown_steps_and_up_works_from_it():
    cash = q.drill_down(DF, [], "Cash")
    crumbs = q.breadcrumb(cash)
    assert [c[0] for c in crumbs] == ["All", "Cash", "Unknown"]  # one Unknown, not four
    assert q.drill_up(cash, 0) == [] and q.drill_up(cash, 1) == ["Cash"]
    assert q.drill_up(["a", "b", "c"], 99) == ["a", "b", "c"] and q.drill_up(["a"], -3) == []


def test_down_then_up_round_trip():
    path = []
    seen = [path]
    for value in ("US Equity", "US", "Large"):
        path = q.drill_down(DF, path, value)
        seen.append(path)
    assert path == ["US Equity", "US", "Large"]
    for i in (2, 1, 0):
        path = q.drill_up(path, i)
        assert path == seen[i]


def test_last_level_does_not_go_deeper():
    deep = ["US Equity", "US", "Large", "Blend", "Technology", "Apple"]
    assert q.drill_down(DF, deep, "VTI") == deep
    assert q.next_level(DF, deep) == "source_holding"


def test_apply_path_filters_by_each_level():
    sub = q.apply_path(DF, ["US Equity", "US", "Large"])
    assert set(sub["underlying_name"]) == {"Apple", "Exxon"}


def test_formatting():
    assert q.fmt_money(123456) == "$1,234.56" and q.fmt_money(-5) == "-$0.05"
    assert q.pct(1, 4) == "25.0%" and q.pct(1, 0) == "0.0%"


def test_method_share_sums_to_total():
    df = pd.DataFrame(
        {"method": ["unclassified", "heuristic", "heuristic", "fund_level"],
         "value_cents": [100, 200, 300, 400]}
    )  # fmt: skip
    m = q.method_share(df)
    assert list(m["method"]) == ["fund_level", "heuristic", "unclassified"]
    assert m["value_cents"].sum() == 1000 and list(m["share"]) == ["40.0%", "50.0%", "10.0%"]


# --- database-backed ------------------------------------------------------------------------
@pytest.fixture(scope="module")
def sample_db(tmp_path_factory):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    d = tmp_path_factory.mktemp("data")
    ctx = cli.make_context(d, FixedSalt("t"), RECORDED.get)
    for f in (
        B / "fidelity/Portfolio_Positions_Nov-29-2026.csv",
        B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv",
        B / "wealthfront/open-tax-lots-2026-11-29.csv",
        B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls",
    ):
        assert import_file(ctx.repo, ctx.accounts, ctx.classifier, f).status == "imported"
    ctx.repo.close()
    return d / "portfolio.db"


def test_readonly_connection_cannot_write(sample_db):
    import sqlite3

    conn = q.connect_readonly(sample_db)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM exposures")


def test_load_exposures_total_matches_sample_totals(sample_db):
    conn = q.connect_readonly(sample_db)
    df = q.load_exposures(conn)
    assert int(df["value_cents"].sum()) == 116434183 + 945482805 + 13496502 + 22849313


def test_filters(sample_db):
    conn = q.connect_readonly(sample_db)
    only = q.load_exposures(conn, q.Filters(institutions=("fidelity",)))
    assert int(only["value_cents"].sum()) == 116434183
    unknown = q.load_exposures(conn, q.Filters(account_types=("Unknown type",)))
    assert len(unknown) == len(q.load_exposures(conn))  # no type confirmed yet
    none = q.load_exposures(conn, q.Filters(account_types=("401k",)))
    assert none.empty


def test_coverage_queries(sample_db):
    conn = q.connect_readonly(sample_db)
    why = q.unclassified_reasons(conn)
    assert len(why) and why["reason"].notna().all()
    accts = q.account_table(conn)
    assert len(accts) == 8 + 1 + 1 + 1
    assert (accts.loc[accts["institution"] == "wealthfront", "cash_included"] == 0).all()
    w = q.warnings(conn, date(2026, 11, 30), 45, 14)
    assert any(x.startswith("Cash not included") for x in w)
    assert not any(x.startswith("Mixed") for x in w)  # 11-27 vs 11-29 is within 14 days
    assert any(x.startswith("Mixed") for x in q.warnings(conn, date(2026, 11, 30), 45, 1))
    assert any(x.startswith("Stale") for x in q.warnings(conn, date(2027, 6, 1), 45, 14))
    assert q.review_count(conn)["unclassified"] > 0 and q.held_snapshots(conn) == 0


def test_full_drill_on_real_sample_reaches_the_leaves_and_sums(sample_db):
    df = q.load_exposures(q.connect_readonly(sample_db))
    path, total = [], int(df["value_cents"].sum())
    assert q.level_children(df, path)["value_cents"].sum() == total
    kids = q.level_children(df, path)
    assert "Unclassified" in set(kids["asset_class"])
    for _ in range(6):
        kids = q.level_children(df, path)
        path = q.drill_down(df, path, kids.iloc[0, 0])
    assert q.next_level(df, path) in ("source_holding", None)


def test_app_renders_the_sample_database_without_errors(sample_db, monkeypatch):
    """The page, against an engine that owns the sample data. It has no data path."""
    from streamlit.testing.v1 import AppTest

    from engine_helpers import free_port, offline_ctx
    from portfolio_xray.engine.server import EmbeddedEngine
    from portfolio_xray.paths import DataPaths

    monkeypatch.delenv("PORTFOLIO_DATA_DIR", raising=False)
    port = free_port()
    emb = EmbeddedEngine(DataPaths.for_root(sample_db.parent), offline_ctx, port=port).start()
    try:
        monkeypatch.setenv("PORTFOLIO_ENGINE_URL", emb.url)
        app = Path(__file__).parent.parent / "src/portfolio_xray/ui/app.py"
        at = AppTest.from_file(str(app), default_timeout=60).run()
        assert not at.exception
        assert any("Unclassified" in w.value for w in at.warning)  # explained, not hidden
        at.session_state["path"] = ["Cash"]
        at.run()
        assert not at.exception
        labels = [b.label for b in at.button if b.key and b.key.startswith("crumb")]
        assert labels[0] == "All" and labels[1] == "Cash"
    finally:
        emb.stop()
