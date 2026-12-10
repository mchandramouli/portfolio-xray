"""Pure UI logic for top names, overlap and look-through coverage. Offline."""

import pandas as pd
import pytest

from p2world import build_world
from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config
from portfolio_xray.importer import import_file
from portfolio_xray.ui import queries as q
from test_rebuild import WF


def frame(rows):
    cols = ["security_id", "underlying_name", "source_holding", "asset_class", "method",
            "value_cents", "data_as_of"]  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


def test_top_names_groups_one_company_across_funds_and_direct_holdings():
    df = frame(
        [
            ("S1", "Apple", "VOO", "US Equity", "lookthrough", 600, "2026-09-30"),
            ("S1", "Apple", "VTI", "US Equity", "lookthrough", 300, "2026-09-30"),
            ("S1", "Apple", "AAPL", "US Equity", "heuristic", 100, None),
            ("S2", "Microsoft", "VOO", "US Equity", "lookthrough", 500, "2026-09-30"),
            (None, "Other (30 names)", "VOO", "US Equity", "fund_level", 400, "2026-09-30"),
            (None, "Bonds", "BND", "US Bonds", "lookthrough", 900, "2026-09-30"),
            (None, "Cash", "X", "Cash", "heuristic", 50, None),
        ]
    )
    t = q.top_names(df)
    assert list(t["name"]) == ["Apple", "Microsoft"]
    assert t.iloc[0]["value_cents"] == 1000 and t.iloc[0]["held_through"] == 3
    assert t.iloc[0]["funds"] == "AAPL, VOO, VTI"
    assert t.iloc[0]["share"] == q.pct(1000, 2850)


def test_top_names_empty_and_limit():
    assert q.top_names(frame([])).empty
    rows = [(f"S{i}", f"N{i}", "F", "US Equity", "lookthrough", 100 - i, None) for i in range(40)]
    assert len(q.top_names(frame(rows), 10)) == 10


def test_overlap_is_symmetric_100_on_the_diagonal_and_correct():
    df = frame(
        [
            ("A", "a", "F1", "US Equity", "lookthrough", 50, None),
            ("B", "b", "F1", "US Equity", "lookthrough", 50, None),
            ("A", "a", "F2", "US Equity", "lookthrough", 25, None),
            ("C", "c", "F2", "US Equity", "lookthrough", 75, None),
            ("D", "d", "F3", "US Equity", "lookthrough", 100, None),
            (None, "bonds", "F4", "US Bonds", "lookthrough", 100, None),
        ]
    )
    m = q.overlap_matrix(df)
    assert set(m.index) == {"F1", "F2", "F3"}  # F4 holds no named stocks
    assert all(m.loc[f, f] == pytest.approx(100.0) for f in m.index)
    assert m.loc["F1", "F2"] == pytest.approx(25.0)  # min(0.5, 0.25) on A only
    assert m.loc["F1", "F2"] == m.loc["F2", "F1"]
    assert m.loc["F1", "F3"] == 0.0


def test_overlap_with_one_fund_is_a_single_cell():
    df = frame([("A", "a", "F1", "US Equity", "lookthrough", 50, None)])
    assert q.overlap_matrix(df).shape == (1, 1)


def test_share_by_method_group_and_filing_dates():
    df = frame(
        [
            ("A", "a", "F", "US Equity", "lookthrough", 600, "2026-07-31"),
            ("B", "b", "F", "US Equity", "proxy", 100, "2026-09-30"),
            (None, "c", "G", "US Equity", "manual", 100, None),
            (None, "d", "H", "Unclassified", "unclassified", 200, None),
        ]
    )
    s = q.share_by_method_group(df)
    assert s["resolved"] == pytest.approx(80.0) and s["unclassified"] == pytest.approx(20.0)
    d = q.dollars_by_filing_date(df)
    assert list(d["data_as_of"]) == ["2026-07-31", "2026-09-30"]
    assert q.share_by_method_group(frame([])) == {"resolved": 0.0, "unclassified": 0.0}


def test_lookthrough_table_flags_a_fund_over_ten_percent_other():
    cov = pd.DataFrame(
        {
            "fund": ["VOO", "PCRIX"], "oldest": ["2026-09-30", "2026-09-30"],
            "newest": ["2026-09-30", "2026-09-30"], "value_cents": [1000, 1000],
            "tail_cents": [40, 0], "other_cents": [-1, -169],
        }
    )  # fmt: skip
    t = q.lookthrough_table(cov)
    assert list(t["flag"]) == ["", "OTHER OVER 10%"]
    assert t.iloc[0]["tail_share"] == 4.0 and t.iloc[1]["other_share"] == -16.9


def test_real_import_feeds_top_names_overlap_and_coverage():
    repo, clf, _ = build_world()
    import_file(repo, Accounts(repo, FixedSalt("t"), Config()), clf, WF)
    conn = repo.conn
    df = q.load_exposures(conn)
    assert "security_id" in df.columns
    t = q.top_names(df, 5)
    assert len(t) == 5 and t["value_cents"].is_monotonic_decreasing
    m = q.overlap_matrix(df)
    assert {"VTI", "VXUS"} <= set(m.index)
    assert m.loc["VTI", "VXUS"] < 15.0  # US total market vs total international: little overlap
    cov = q.lookthrough_table(q.lookthrough_coverage(conn))
    assert {"VTI", "VXUS"} <= set(cov["fund"])
    assert q.dollars_by_filing_date(df)["data_as_of"].nunique() >= 2
