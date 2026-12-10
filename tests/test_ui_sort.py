"""Task 3.36b: the page sorts the three clickable tables itself, on the underlying values."""

import pandas as pd

import old_queries as q
from test_ui_queries import DF, frame

COLS = {"Name": ("name", "text"), "Value": ("cents", "number"), "Share": ("cents", "number")}
SRC = pd.DataFrame(
    {"name": ["beta", "Alpha", "gamma", "Delta"], "cents": [1000, 900, -50, 900]},
    index=[10, 11, 12, 13],
)


def names(df) -> list[str]:
    return df["name"].tolist()


def test_no_sort_leaves_the_frame_as_it_is():
    assert q.sort_frame(SRC, COLS, None).equals(SRC)
    assert q.sort_frame(SRC, COLS, ("Nope", True)).equals(SRC)  # an unknown column: left alone


def test_value_sorts_as_a_number_not_as_the_text_shown():
    shown = SRC["cents"].map(q.fmt_money)
    assert shown.sort_values().tolist()[0] != shown[SRC["cents"].idxmin()]  # text order is wrong
    asc = q.sort_frame(SRC, COLS, ("Value", True))
    assert asc["cents"].tolist() == [-50, 900, 900, 1000]  # $9.00 before $10.00
    assert asc["cents"].tolist() == sorted(SRC["cents"])
    desc = q.sort_frame(SRC, COLS, ("Value", False))
    assert desc["cents"].tolist() == sorted(SRC["cents"], reverse=True)


def test_share_sorts_by_the_same_cents_as_value():
    assert names(q.sort_frame(SRC, COLS, ("Share", False))) == names(
        q.sort_frame(SRC, COLS, ("Value", False))
    )


def test_names_sort_without_regard_to_case_and_ties_break_by_name():
    assert names(q.sort_frame(SRC, COLS, ("Name", True))) == ["Alpha", "beta", "Delta", "gamma"]
    assert names(q.sort_frame(SRC, COLS, ("Name", False))) == ["gamma", "Delta", "beta", "Alpha"]
    tied = q.sort_frame(SRC, COLS, ("Value", True))  # Alpha and Delta tie on 900: by name
    assert names(tied)[1:3] == ["Alpha", "Delta"]
    assert names(q.sort_frame(SRC, COLS, ("Value", False)))[1:3] == ["Alpha", "Delta"]


def test_first_click_is_a_to_z_for_names_and_largest_first_for_values_then_it_reverses():
    s = q.click_sort(None, "Name", COLS)
    assert s == ("Name", True)
    assert q.click_sort(s, "Name", COLS) == ("Name", False)
    assert q.click_sort(("Name", False), "Name", COLS) == ("Name", True)
    v = q.click_sort(None, "Value", COLS)
    assert v == ("Value", False)
    assert q.click_sort(v, "Value", COLS) == ("Value", True)
    assert q.click_sort(v, "Name", COLS) == ("Name", True)  # another header: its own first click
    assert q.click_sort(("Name", False), "Share", COLS) == ("Share", False)


def test_a_sort_keeps_every_row_and_the_total_and_the_original_index():
    for sort in [(c, a) for c in COLS for a in (True, False)]:
        out = q.sort_frame(SRC, COLS, sort)
        assert sorted(out.index) == sorted(SRC.index)  # same rows, original positions kept
        assert out["cents"].sum() == SRC["cents"].sum()
        assert out.loc[10, "name"] == "beta"  # a row keeps its own index label


def test_the_arrow_is_on_the_sorted_header_only_and_maps_back():
    assert q.header_labels(COLS, None) == {"Name": "Name", "Value": "Value", "Share": "Share"}
    up = q.header_labels(COLS, ("Value", True))
    down = q.header_labels(COLS, ("Value", False))
    assert up == {"Name": "Name", "Value": "Value ▲", "Share": "Share"}
    assert down["Value"] == "Value ▼" and down["Name"] == "Name" and down["Share"] == "Share"
    for labels in (None, up, down):
        for shown in (labels or q.header_labels(COLS, None)).values():
            assert q.header_column(shown, COLS) in COLS
    assert q.header_column("Value ▲", COLS) == "Value"
    assert q.header_column("Value ▼", COLS) == "Value"
    assert q.header_column("Value", COLS) == "Value"
    assert q.header_column("Something else", COLS) is None


def test_pinned_rows_stay_last_under_every_sort():
    src = pd.DataFrame({"name": ["a", "No sector", "b"], "cents": [5, 9000, 7]})
    cols = {"Name": ("name", "text"), "Value": ("cents", "number")}
    for sort in [(c, a) for c in cols for a in (True, False)]:
        out = q.sort_frame(src, cols, sort, pin_last=("name", ["No sector"]))
        assert out["name"].iloc[-1] == "No sector"
        assert sorted(out["name"]) == sorted(src["name"])


def test_the_sector_table_keeps_total_last_and_no_sector_last_among_sectors():
    rows = [dict(DF.iloc[i]) for i in range(len(DF))]
    rows.append(dict(rows[0], sector="Unknown", underlying_name="Nameless", value_cents=5000))
    df = frame(rows)
    default = q.sector_table(df)
    assert q.sector_table(df, None).equals(default)  # the default order is what it was
    for sort in [(c, a) for c in q.SECTOR_COLUMNS for a in (True, False)]:
        t = q.sector_table(df, sort)
        assert t["Sector"].iloc[-1] == "Total"
        assert t["Sector"].iloc[-2] == q.NO_SECTOR
        assert sorted(t["Sector"]) == sorted(default["Sector"])  # same rows
        assert t.iloc[-1].tolist() == default.iloc[-1].tolist()  # same Total row
    by_name = q.sector_table(df, ("Sector", True))["Sector"].tolist()[:-2]
    assert by_name == sorted(by_name, key=str.lower)
    by_value = q.sector_table(df, ("Value", True))
    cents = [
        int(df[df["asset_class"].isin(q.STOCK_CLASSES) & (df["sector"] == s)]["value_cents"].sum())
        for s in by_value["Sector"].tolist()[:-2]
    ]
    assert cents == sorted(cents)  # by the dollars, not by the text "$300.00" vs "$1,000.00"


def test_the_drill_table_follows_the_sorted_source_rows():
    kids = q.level_children(DF, [])
    ordered = q.sort_frame(kids, q.drill_columns("asset_class"), ("Asset class", True))
    shown = q.drill_table(ordered, "asset_class", int(kids["value_cents"].sum()))
    assert shown["Asset class"].tolist() == sorted(kids["asset_class"], key=str.lower)
    assert shown["Value"].tolist() == [q.fmt_money(int(c)) for c in ordered["value_cents"]]


def test_the_classify_columns_sort_value_by_cents():
    held = q.held_frame(
        [
            dict(symbol="A", cusip=None, description="x", reason="r", value_cents=1000),
            dict(symbol="B", cusip=None, description="y", reason="r", value_cents=900),
        ]
    )
    out = q.sort_frame(held, q.CLASSIFY_COLUMNS, ("value", True))
    assert out["symbol"].tolist() == ["B", "A"] and out.index.tolist() == [1, 0]
    assert q.click_sort(None, "value", q.CLASSIFY_COLUMNS) == ("value", False)
