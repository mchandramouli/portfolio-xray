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


def test_levels_with_one_value_are_skipped():
    # US Equity: every row is region US, so the drill goes straight to size
    eq = q.drill_down(DF, [], "US Equity")
    assert eq == ["US Equity", "US"] and q.next_level(DF, eq) == "cap"
    # bonds: region US, then cap, style and sector are all Unknown: land on the underlying level
    bonds = q.drill_down(DF, [], "US Bonds")
    fund = q.holding_key(None, "Fund")  # a row with no identifier keeps its name
    assert bonds == ["US Bonds", "US", "Unknown", "Unknown", "Unknown", fund]
    assert q.next_level(DF, bonds) == "source_holding"  # the one bond group has one name too
    # cash: region is already Unknown, so everything through sector is skipped at once
    cash = q.drill_down(DF, [], "Cash")
    sweep = q.holding_key(None, "Sweep")  # DF has no identifiers: the name is the key
    assert cash == ["Cash", "Unknown", "Unknown", "Unknown", "Unknown", sweep]
    assert q.next_level(DF, cash) == "source_holding"


def test_a_one_value_level_that_is_not_unknown_is_skipped_and_nothing_is_lost():
    df = frame(
        [dict(asset_class="A", region="US", cap="Large", style="Blend", value_cents=7),
         dict(asset_class="A", region="US", cap="Mid", style="Blend", value_cents=5),
         dict(asset_class="B", region="Intl", cap="Large", style="Blend", value_cents=3)]
    )  # fmt: skip
    # region is "US" in every row under A, and style is "Blend" in every row under A and cap
    assert q.effective_path(df, ["A"]) == ["A", "US"]
    big = q.drill_down(df, ["A"], "US")
    assert big == ["A", "US"] and q.next_level(df, big) == "cap"
    large = q.drill_down(df, big, "Large")
    # style ("Blend") and sector, name and holding ("Unknown") each have one value: all skipped
    assert large == ["A", "US", "Large", "Blend", "Unknown", q.holding_key(None, "Unknown")]
    # the rows under a path are the rows under its skipped prefix; the level total is unchanged
    assert q.apply_path(df, ["A"])["value_cents"].sum() == 12
    assert q.apply_path(df, q.effective_path(df, ["A"]))["value_cents"].sum() == 12
    assert q.level_children(df, q.effective_path(df, ["A"]))["value_cents"].sum() == 12
    # several levels in a row can be skipped
    one = frame([dict(asset_class="Z", region="R", cap="C", style="S", sector="T", value_cents=4)])
    assert q.effective_path(one, ["Z"]) == ["Z", "R", "C", "S", "T", q.holding_key(None, "Unknown")]


def test_a_level_with_two_values_is_not_skipped_even_if_one_is_unknown():
    mixed = frame(
        [dict(asset_class="A", region="US", cap="Large", value_cents=1),
         dict(asset_class="A", region="US", cap="Unknown", value_cents=1)]
    )  # fmt: skip
    assert q.drill_down(mixed, [], "A") == ["A", "US"]  # region has one value; cap has two
    assert q.effective_path(mixed, ["A", "US"]) == ["A", "US"]


def test_breadcrumb_shows_the_values_chosen_and_not_the_skipped_levels():
    eq = q.drill_down(DF, [], "US Equity")
    assert [c[0] for c in q.breadcrumb(DF, eq)] == ["All", "US Equity"]  # "US" was skipped
    large = q.drill_down(DF, eq, "Large")
    crumbs = q.breadcrumb(DF, large)
    assert [c[0] for c in crumbs] == ["All", "US Equity", "Large"]
    assert [c[1] for c in crumbs] == [0, 1, 3]  # "Large" is the third step of the path
    assert q.drill_up(large, 1) == ["US Equity"]  # a click on "US Equity" keeps its step only
    cash = q.drill_down(DF, [], "Cash")
    assert [c[0] for c in q.breadcrumb(DF, cash)] == ["All", "Cash"]  # four skipped steps
    assert q.drill_up(cash, 0) == [] and q.drill_up(cash, 1) == ["Cash"]
    assert q.drill_up(["a", "b", "c"], 99) == ["a", "b", "c"] and q.drill_up(["a"], -3) == []


def test_down_then_up_round_trip():
    path = []
    seen = [path]
    for value in ("US Equity", "Large"):  # the user's two clicks; "US" is skipped in between
        path = q.drill_down(DF, path, value)
        seen.append(path)
    assert seen[1] == ["US Equity", "US"]
    assert seen[2] == ["US Equity", "US", "Large", "Blend"]  # style has one value: skipped too
    assert [c[0] for c in q.breadcrumb(DF, path)] == ["All", "US Equity", "Large"]
    path = q.drill_up(path, 1)  # the "US Equity" part: its own step only
    assert path == ["US Equity"]
    assert q.effective_path(DF, path) == seen[1]  # the page re-applies the skip
    assert q.drill_up(path, 0) == []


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
        from portfolio_xray.engine.client import EngineClient

        EngineClient(emb.url).post(
            "/settings/contact", {"contact": "Test Person x@example.invalid"}
        )
        at = AppTest.from_file(str(app), default_timeout=60)
        at.session_state["goto"] = "portfolio"  # what "Go to Portfolio" sets
        at.run()
        assert not at.exception
        assert not [w for w in at.warning if "Unclassified:" in w.value]  # 3.36 (e): removed
        at.session_state["path"] = ["Cash"]
        at.run()
        assert not at.exception
        labels = [b.label for b in at.button if b.key and b.key.startswith("crumb")]
        assert labels[0] == "All >" and labels[1] == "Cash"  # the last part is the current one
    finally:
        emb.stop()


# --- task 3.32 (g), (h), (i) and (j): the tables' own arithmetic ----------------------------
def _stocks(n_funds=3, per=40):
    """Stocks held through funds, plus funds not looked through, bonds and cash."""
    rows = []
    for f in range(n_funds):
        for k in range(per):
            rows.append(dict(
                asset_class="US Equity", region="US", cap="Large", style="Blend",
                sector="Tech", underlying_name=f"Co{k}", security_id=f"S{k}",
                source_holding=f"FUND{f}", method="lookthrough", value_cents=100 + k + f,
            ))  # fmt: skip
    rows += [
        dict(asset_class="US Equity", region="US", cap="Large", style="Blend", sector="Tech",
             underlying_name="Fund as a whole", security_id=None, source_holding="X",
             method="fund_level", value_cents=777),
        dict(asset_class="US Bonds", underlying_name="Bonds (US)", security_id=None,
             source_holding="B", method="lookthrough", value_cents=555),
        dict(asset_class="Cash", underlying_name="Sweep", security_id="CASH1",
             source_holding="C", method="heuristic", value_cents=333),
        dict(asset_class="US Equity", underlying_name="Mystery", security_id=None,
             source_holding="M", method="unclassified", value_cents=222),
    ]  # fmt: skip
    df = frame(rows)
    df["security_id"] = df["security_id"].astype(object)
    return df


def test_contributors_title_count_and_not_shown_amount_come_from_the_frame():
    df = _stocks()
    sub = q.apply_path(df, ["US Equity"])
    top, count, not_shown = q.contributors(sub)
    keys = sub.assign(k=[q.holding_key(i, n) for i, n in zip(
        sub["security_id"], sub["underlying_name"], strict=True)])  # fmt: skip
    groups = keys.groupby("k")["value_cents"].sum()  # one per holding, not per fund and name
    here = int(sub["value_cents"].sum())
    assert count == len(groups) and len(top) == min(25, count)
    assert q.contributors_title(count) == f"Top 25 of {len(groups):,} contributors"
    assert int(top["value_cents"].sum()) + not_shown == here  # shown plus not shown = the level
    assert not_shown == int(groups.sort_values(ascending=False).iloc[25:].sum())
    assert top["Share"].iloc[0] == q.pct(int(top["value_cents"].iloc[0]), here)


def test_contributors_is_one_row_per_holding_with_held_through_and_methods_in_order():
    rows = [
        dict(asset_class="US Equity", security_id="S1", underlying_name="NVIDIA CORP",
             source_holding="F1", method="reference", value_cents=500),
        dict(asset_class="US Equity", security_id="S1", underlying_name="NVIDIA CORP",
             source_holding="F1", method="lookthrough", value_cents=100),
        dict(asset_class="US Equity", security_id="S2", underlying_name="Solo",
             source_holding="F1", method="lookthrough", value_cents=50),
        dict(asset_class="US Equity", security_id="S1", underlying_name="Nvidia Corporation",
             source_holding="F2", method="lookthrough", value_cents=40),
    ]  # fmt: skip
    df = frame(rows)
    top, count, not_shown = q.contributors(df)
    assert count == 2 and not_shown == 0
    nv = top[top["holding_name"] == "NVIDIA CORP"].iloc[0]  # the spelling with the most dollars
    assert nv["value_cents"] == sum(r["value_cents"] for r in rows if r["security_id"] == "S1")
    assert nv["methods"] == "lookthrough, reference"  # METHODS order, each once
    assert nv["held_through"] == "2 holdings"
    solo = top[top["holding_name"] == "Solo"].iloc[0]
    assert solo["held_through"] == "F1" and solo["methods"] == "lookthrough"


def test_contributors_with_25_or_fewer_rows_has_a_plain_title_and_nothing_left_out():
    sub = q.apply_path(DF, ["US Equity"])
    top, count, not_shown = q.contributors(sub)
    assert count <= 25 and not_shown == 0 and q.contributors_title(count) == "Contributors"


@pytest.mark.parametrize("flt", [None, "FUND0"])
def test_top_names_three_parts_add_to_the_total_to_the_cent(flt):
    df = _stocks()
    if flt:  # a filter, as an account filter would: only some rows remain
        df = df[df["source_holding"].isin([flt, "B", "C"])]
    parts = q.name_totals(df, 25)
    total = int(df["value_cents"].sum())
    assert parts["total"] == total
    assert parts["top"] + parts["other_singles"] + parts["not_single"] == total
    shown = q.top_names(df, 25)
    assert parts["top"] == int(shown["value_cents"].sum()) and len(shown) == 25
    singles = q.single_names(df)
    assert parts["top"] + parts["other_singles"] == int(singles["value_cents"].sum())
    assert q.name_count(df) == singles["security_id"].nunique() == 40
    # the funds not looked through, the bond group, the cash line and Unclassified are not names;
    # the filter keeps the bond (B) and cash (C) rows but not the others
    kept = {"B", "C"} if flt else {"X", "B", "C", "M"}
    assert parts["not_single"] == int(df[df["source_holding"].isin(kept)]["value_cents"].sum())
    if not flt:
        assert parts["not_single"] == 777 + 555 + 333 + 222


def test_the_method_table_total_equals_the_portfolio_total_and_every_method_is_explained():
    df = _stocks()
    t = q.method_table(df)
    assert t.iloc[-1]["Method"] == "Total" and t.iloc[-1]["Value"] == q.fmt_money(
        int(df["value_cents"].sum())
    )
    listed = [m for m in t["Method"] if m != "Total"]
    assert set(listed) == set(df["method"]) and listed == sorted(listed, key=q.METHODS.index)
    for method in listed:  # each method that appears has a sentence
        assert q.METHOD_EXPLANATIONS[method].endswith(".")
        assert (
            t.loc[t["Method"] == method, "What it means"].iloc[0] == q.METHOD_EXPLANATIONS[method]
        )
    assert set(q.METHODS) == set(q.METHOD_EXPLANATIONS)  # and no method is without one
    parts = [int(df.loc[df["method"] == m, "value_cents"].sum()) for m in listed]
    assert sum(parts) == int(df["value_cents"].sum())


def test_the_drill_table_uses_plain_names_and_the_chart_has_no_here_label():
    kids = q.level_children(DF, [])
    shown = q.drill_table(kids, "asset_class", int(DF["value_cents"].sum()))
    assert list(shown.columns) == ["Asset class", "Value", "Share"]
    cap = q.drill_table(q.level_children(DF, ["US Equity", "US"]), "cap", 1000)
    assert list(cap.columns) == ["Size", "Value", "Share"]
    fig = q.level_chart(kids[kids["value_cents"] > 0], "asset_class")
    assert "here" not in list(fig.data[0].labels) and (fig.data[0].parents == "").all()


def test_held_holdings_with_no_symbol_or_cusip_have_empty_text_never_nan():
    rows = [
        dict(symbol=None, cusip=None, description="NO ID", reason="r", value_cents=100),
        dict(symbol=None, cusip="123456789", description="BY CUSIP", reason="r", value_cents=200),
        dict(symbol="AB", cusip=None, description="BY SYMBOL", reason="r", value_cents=300),
    ]
    held = q.held_frame(rows)
    assert not held[["symbol", "cusip"]].isna().any().any()
    labels = [q.holding_label(r) for r in held.to_dict("records")]
    assert labels == ["NO ID | $1.00", "123456789 | BY CUSIP | $2.00", "AB | BY SYMBOL | $3.00"]
    assert all("nan" not in label for label in labels)
    body = q.classify_body(held.iloc[0].to_dict(), "VOO", None, "confirmed")
    assert body["description"] == "NO ID" and body["symbol"] is None and body["cusip"] is None
    import json

    json.dumps(body, allow_nan=False)  # what the engine client does: no NaN gets through
    cusip = q.classify_body(held.iloc[1].to_dict(), "VOO", None, "confirmed")
    assert cusip["cusip"] == "123456789" and cusip["description"] is None
    sym = q.classify_body(held.iloc[2].to_dict(), "VOO", None, "confirmed")
    assert sym["symbol"] == "AB" and sym["cusip"] is None and sym["description"] is None


def test_the_contact_form_joins_name_and_email_and_refuses_a_bad_email():
    from portfolio_xray.ui.views.setup import join_contact

    assert join_contact("  Test   Person ", " person@example.invalid ") == (
        "Test Person person@example.invalid",
        None,
    )
    for name, email in (("", "a@b.c"), ("N", ""), ("N", "no-at-sign"), ("N", "@b.c"),
                        ("N", "a@"), ("N", "a b@c.d")):  # fmt: skip
        contact, problem = join_contact(name, email)
        assert contact == "" and problem


# --- task 3.33 (0): the asset-class level is never skipped ----------------------------------
def test_one_asset_class_still_shows_the_asset_class_level_and_the_breadcrumb_names_it():
    df = frame(  # a filter left one asset class, as a 401(k) or cash-only account would
        [dict(asset_class="US Equity", region="US", cap="Large", style="Blend", sector="Tech",
              underlying_name="Apple", source_holding="VTI", value_cents=600),
         dict(asset_class="US Equity", region="US", cap="Mid", style="Growth", sector="Energy",
              underlying_name="Mid Co", source_holding="VO", value_cents=400)]
    )  # fmt: skip
    assert q.effective_path(df, []) == []  # opens on the asset-class level
    assert q.next_level(df, []) == "asset_class"
    assert len(q.level_children(df, [])) == 1  # a table of one row, as the task says
    path = q.drill_down(df, [], "US Equity")  # ticking it
    assert path[0] == "US Equity" and q.next_level(df, path) == "cap"  # region still skipped
    assert [c[0] for c in q.breadcrumb(df, path)] == ["All", "US Equity"]  # the class is named
    assert q.drill_up(path, 0) == [] and q.effective_path(df, q.drill_up(path, 0)) == []


def test_a_cash_only_frame_opens_on_one_asset_class_and_loses_nothing():
    df = frame([dict(asset_class="Cash", underlying_name="Sweep", source_holding="SPAXX",
                     value_cents=250)])  # fmt: skip
    assert q.effective_path(df, []) == []
    cash = q.drill_down(df, [], "Cash")
    assert [c[0] for c in q.breadcrumb(df, cash)] == ["All", "Cash"]
    assert int(q.apply_path(df, cash)["value_cents"].sum()) == int(df["value_cents"].sum())


# --- task 3.34: sectors ----------------------------------------------------------------------
def test_sector_totals_sum_to_the_stock_dollars_with_no_sector_last():
    rows = [dict(DF.iloc[i]) for i in range(len(DF))]
    rows.append(dict(rows[0], sector="Unknown", underlying_name="Nameless", value_cents=5000))
    rows.append(dict(rows[0], asset_class="Intl Equity", sector="Energy", value_cents=250))
    df = frame(rows)
    stocks = int(df[df["asset_class"].isin(q.STOCK_CLASSES)]["value_cents"].sum())
    t = q.sector_totals(df)
    assert int(t["value_cents"].sum()) == stocks == q.stock_dollars(df)
    assert (
        t["sector"].iloc[-1] == q.NO_SECTOR and t["value_cents"].iloc[-1] == 5000
    )  # last, though largest
    named = t.iloc[:-1]
    assert named["value_cents"].is_monotonic_decreasing and q.NO_SECTOR not in set(named["sector"])
    for sector, cents in zip(named["sector"], named["value_cents"], strict=True):
        want = df[df["asset_class"].isin(q.STOCK_CLASSES) & (df["sector"] == sector)]
        assert cents == int(want["value_cents"].sum())  # bonds, cash and Other are not in it


def test_no_sector_is_left_out_when_it_is_zero_and_the_table_has_no_total_row():
    t = q.sector_totals(DF)
    assert q.NO_SECTOR not in set(t["sector"])
    table = q.sector_table(DF)
    stocks = q.stock_dollars(DF)
    assert list(table.columns) == ["Sector", "Share"]  # two columns, no Total row
    assert "Total" not in table["Sector"].tolist()
    assert table["Sector"].tolist() == t["sector"].tolist()
    first = table.iloc[0]  # each share is of the stock dollars
    assert first["Share"] == q.pct(int(t["value_cents"].iloc[0]), stocks)


def test_no_sector_row_is_last_in_the_table_whatever_its_size():
    big = dict(asset_class="US Equity", sector="Unknown", value_cents=9000, underlying_name="A")
    small = dict(asset_class="US Equity", sector="Energy", value_cents=100, underlying_name="B")
    df = frame([big, small])
    table = q.sector_table(df)
    assert table["Sector"].tolist() == ["Energy", q.NO_SECTOR]


def test_a_frame_with_no_stock_rows_has_no_sectors():
    df = DF[~DF["asset_class"].isin(q.STOCK_CLASSES)]
    assert q.stock_dollars(df) == 0 and q.sector_totals(df).empty
    assert q.sector_table(df).empty


def test_a_classified_stock_with_no_sector_goes_to_no_sector_and_unclassified_stays_out():
    unc = frame([dict(asset_class="Unclassified", sector="Unknown", value_cents=700,
                      underlying_name="Mystery")])  # fmt: skip
    assert q.stock_dollars(pd.concat([DF, unc])) == q.stock_dollars(DF)
    now = unc.assign(asset_class="US Equity")  # classified by a row with no sector
    both = pd.concat([DF, now])
    t = q.sector_totals(both)
    assert q.stock_dollars(both) == q.stock_dollars(DF) + 700
    assert t.iloc[-1].tolist() == [q.NO_SECTOR, 700]


def test_sector_chart_is_a_horizontal_picture_labelled_with_dollars_and_percent():
    t = q.sector_totals(DF)
    fig = q.sector_chart(t)
    bar = fig.data[0]
    assert bar.orientation == "h" and list(bar.x) == t["value_cents"].div(100).tolist()
    assert list(bar.y)[0] == t["sector"].iloc[0]  # largest at the top
    stocks = q.stock_dollars(DF)
    assert (
        bar.text[0] == f"{q.fmt_money(int(t['value_cents'].iloc[0]))} "
        f"({q.pct(int(t['value_cents'].iloc[0]), stocks)})"
    )
    assert q.CHART_CONFIG["staticPlot"] is True


def test_the_open_sector_stays_until_another_is_clicked():
    from portfolio_xray.ui import frames as fr

    named = fr.sector_totals(DF)["sector"].tolist()
    a, b = named[0], named[1]
    assert fr.kept_sector(None, a, DF) == a  # a row click opens it
    assert fr.kept_sector(a, None, DF) == a  # a redraw (a sort) keeps it
    assert fr.kept_sector(None, None, DF) is None  # nothing chosen, nothing clicked
    assert fr.kept_sector(a, b, DF) == b  # another sector's row replaces it


def test_the_open_sector_closes_when_a_filter_leaves_it_no_dollars():
    from portfolio_xray.ui import frames as fr

    assert "Technology" in fr.sector_totals(DF)["sector"].tolist()
    no_tech = DF[DF["sector"] != "Technology"]
    assert fr.kept_sector("Technology", None, no_tech) is None
    assert fr.kept_sector("Energy", None, no_tech) == "Energy"


STAMP = "2026-12-06T01:21:47+00:00"


@pytest.mark.parametrize(
    ("tz", "want"),
    [
        ("America/Chicago", "2026-12-05"),  # an evening import in Chicago: still the 5th
        ("UTC", "2026-12-06"),
        ("Asia/Kolkata", "2026-12-06"),
        (None, "2026-12-06 (UTC)"),  # the browser gave no timezone
        ("", "2026-12-06 (UTC)"),
        ("Not/AZone", "2026-12-06 (UTC)"),  # a name that does not resolve is no timezone
    ],
)
def test_the_imported_date_is_the_users_own_day(tz, want):
    from portfolio_xray.ui import frames as fr

    assert fr.imported_on(STAMP, tz) == want


def test_imported_on_reads_a_timestamp_with_no_offset_as_utc():
    from portfolio_xray.ui import frames as fr

    assert fr.imported_on("2026-12-06T01:21:47", "America/Chicago") == "2026-12-05"


def test_the_container_image_resolves_timezone_names():
    """The image installs `tzdata` (a dependency of the locked environment); without it a
    zone name would not resolve there and the page would fall back to the UTC date."""
    from zoneinfo import ZoneInfo

    ZoneInfo("America/Chicago")
    import importlib.util

    assert importlib.util.find_spec("tzdata") is not None


def test_applied_filter_skips_what_is_closed_or_gone():
    from portfolio_xray.ui import frames as fr

    saved = {"accounts": ["a", "b", "c"], "account_types": ["IRA", "HSA"],
             "institutions": ["fidelity", "gone"]}  # fmt: skip
    got = fr.applied_filter(saved, {"a": "A", "c": "C"}, ["IRA", "Roth"], ["fidelity"])
    assert got == {"accounts": ["a", "c"], "account_types": ["IRA"], "institutions": ["fidelity"]}


def test_saved_frame_names_a_held_and_a_not_held_entry():
    from portfolio_xray.ui import frames as fr

    entries = [
        {"key": "cusip", "value": "59515R401", "proxy": "VOO", "rows": [], "status": "confirmed",
         "description": "VANG 500 INDEX TRUST", "value_cents": 123},
        {"key": "symbol", "value": "ZZ", "proxy": None, "status": "estimate",
         "rows": [{"asset_class": "Cash"}, {"asset_class": "US Bonds"}],
         "description": None, "value_cents": 0},
    ]  # fmt: skip
    t = fr.saved_table(fr.saved_frame(entries))
    assert t["Holding"].tolist() == ["VANG 500 INDEX TRUST", "ZZ (not held)"]
    assert t["Classified as"].tolist() == ["as VOO", "rows: Cash, US Bonds"]
    assert t["Value"].tolist() == [fr.fmt_money(123), fr.fmt_money(0)]


# --- task 3.39 (a): one holding per identifier ---------------------------------------------------
def _spellings():
    def row(sid, name, v, **kw):
        return dict(asset_class="US Equity", region="US", cap="Large", style="Blend",
                    sector="Tech", security_id=sid, underlying_name=name, source_holding="F",
                    method="lookthrough", value_cents=v, **kw)  # fmt: skip

    return frame([
        row("N1", "NVIDIA CORP", 900), row("N1", "Nvidia Corporation", 100),
        row("N1", "NVIDIA CORP", 50), row("A1", "ACME INC", 70), row("B1", "ACME INC", 60),
        row(None, "Other (3 names)", 40), row(None, "Other (3 names)", 10),
    ])  # fmt: skip


def test_one_identifier_is_one_holding_shown_with_its_biggest_spelling():
    d = q.with_holding(_spellings())
    nv = d[d["security_id"] == "N1"]
    assert nv["holding"].nunique() == 1 and set(nv["holding_name"]) == {"NVIDIA CORP"}
    assert q.with_holding(d) is d  # worked out once: a frame that has it is left as it is


def test_two_identifiers_with_one_shown_name_stay_two_holdings():
    d = q.with_holding(_spellings())
    acme = d[d["underlying_name"] == "ACME INC"]
    assert acme["security_id"].nunique() == 2 and acme["holding"].nunique() == 2
    assert set(acme["holding_name"]) == {"ACME INC"}
    top, count, _ = q.sector_holdings(d, "Tech")
    assert count == 4  # N1, A1, B1 and the tail: grouped by identifier, never by shown name
    assert sorted(top["holding_name"]) == ["ACME INC", "ACME INC", "NVIDIA CORP", "Other (3 names)"]
    assert int(top["value_cents"].sum()) == int(d["value_cents"].sum())
    labels = q.chart_labels(
        q.level_children(d, ["US Equity", "US", "Large", "Blend", "Tech"]),
        "holding",
        q.holding_names(d),
    )
    assert len(set(labels)) == len(labels)  # the treemap has a tile for each


def test_rows_with_no_identifier_keep_their_name_and_never_join_an_identifier():
    d = q.with_holding(_spellings())
    tail = d[d["security_id"].isna()]
    assert set(tail["holding"]) == {q.holding_key(None, "Other (3 names)")}
    assert not set(tail["holding"]) & set(d[d["security_id"].notna()]["holding"])
    assert q.holding_key(None, "N1") != q.holding_key("N1", "x")  # a name is not an identifier


def test_a_shown_name_ties_go_to_the_first_by_alphabet():
    df = frame([dict(asset_class="US Equity", security_id="T", underlying_name=n,
                     source_holding="F", method="lookthrough", value_cents=10)
                for n in ("Zed", "Abe")])  # fmt: skip
    assert set(q.with_holding(df)["holding_name"]) == {"Abe"}


def test_top_names_takes_its_name_from_the_same_function():
    d = _spellings()
    t = q.top_names(d)
    nv = t[t["name"].str.contains("NVIDIA", case=False)]
    assert len(nv) == 1 and nv["name"].iloc[0] == "NVIDIA CORP"


def test_holding_level_totals_equal_name_level_totals_to_the_cent():
    d = _spellings()
    path = ["US Equity", "US", "Large", "Blend", "Tech"]
    by_holding = q.level_children(d, path, "holding")
    assert int(by_holding["value_cents"].sum()) == int(q.apply_path(d, path)["value_cents"].sum())
    assert by_holding["holding"].is_unique
