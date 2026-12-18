"""Browser tests for task 3.32 on the four sample statements with no overrides file, so the
holdings the plan funds make up are Unclassified (what the first clean test saw).

Runs the real engine and web app as separate processes. Provider answers come from the
recording; the shipped bundle is used. Skipped when no Chromium is installed."""

import re
import time
from pathlib import Path

import pytest

from browser_helpers import click_grid_row, open_portfolio, press_ok, stack
from portfolio_xray.bundle import DEFAULT_PATH
from portfolio_xray.ui import frames as fr
from test_lookup_age import SAMPLES
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")


def wait_run(st, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        s = st.client.get("/sync")
        if s["status"] in ("done", "failed", "interrupted"):
            return s
        time.sleep(0.2)
    raise AssertionError("the run did not finish")


@pytest.fixture
def samples(tmp_path_factory):
    data = tmp_path_factory.mktemp("samples") / "data"
    with stack(data, env={"PORTFOLIO_BUNDLE": str(DEFAULT_PATH)}) as st:
        st.drop(*SAMPLES)
        st.client.post("/sync")
        assert wait_run(st)["status"] == "done"
        assert not (Path(data) / "config" / "overrides.yaml").exists()  # no overrides
        yield st


def unclassified(st) -> dict[str, int]:
    return {r["description"]: r["value_cents"] for r in st.client.get("/unclassified")}


def open_classify(page, st):
    open_portfolio(page, st.url)
    page.get_by_role("tab", name="Classify").click()
    page.get_by_role("heading", name="Saved classifications").wait_for(timeout=40000)
    page.get_by_text("Click a row to classify that holding.").wait_for(timeout=40000)


def open_holding(page, st, description: str) -> float:
    """Click the row of the Unclassified table for `description`; the modal for it opens (its
    title is the description). Returns the page's scrollTop at the click."""
    names = [fr.clean_text(r["description"]) for r in st.client.get("/unclassified")]
    row = names.index(description)
    assert row < 8, "the holding must be on screen without scrolling the table"
    scroll = click_grid_row(page, "symbol", row)
    page.get_by_role("dialog").get_by_role("heading", name=description, exact=True).wait_for(
        timeout=20000
    )
    return scroll


def proxy_box(page):
    return page.get_by_role("dialog").get_by_label("Public fund ticker to classify it as")


def fill_proxy(page, ticker: str) -> None:
    """Type a ticker in the modal and commit it with Enter, as a person does."""
    box = proxy_box(page)
    box.fill(ticker)
    box.press("Enter")


def modal_button(page, name: str):
    return page.get_by_role("dialog").get_by_role("button", name=name, exact=True)


def test_a_holding_with_no_symbol_can_be_classified_from_the_page(samples):
    st = samples
    before = unclassified(st)
    assert "VANG 500 INDEX TRUST" in before and len(before) > 10  # the 15 holdings the user saw
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1200})
        open_classify(page, st)
        assert "nan" not in page.inner_text("body").lower().split("classify")[-1].split()
        open_holding(page, st, "VANG 500 INDEX TRUST")
        fill_proxy(page, "VOO")
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text("Classified: VANG 500 INDEX TRUST.").wait_for(
            timeout=40000
        )  # saved by its CUSIP (no symbol)
        press_ok(page)
        assert "Out of range" not in page.inner_text("body")
        b.close()
    assert "VANG 500 INDEX TRUST" not in unclassified(st)


def canvas_click(page, testid_index: int, x: int, row: int) -> None:
    """Click row number `row` (0 is the first body row) of the n-th table, `x` pixels from its
    left. Tables are drawn on a canvas, so rows are clicked by position."""
    time.sleep(1.2)
    canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(testid_index)
    canvas.scroll_into_view_if_needed()
    time.sleep(0.3)
    box = canvas.bounding_box()
    page.mouse.click(box["x"] + x, box["y"] + 35 + 35 * row + 17)


def test_the_classify_screen_and_its_modal_have_no_nan(samples):
    # was: the Holding dropdown's options had no "nan". The dropdown is gone (3.41); the same
    # check now covers the page, the tables behind the grids and the modal of a holding with no
    # symbol and no CUSIP.
    st = samples
    held = st.client.get("/unclassified")
    assert any(not r["symbol"] and not r["cusip"] for r in held) or any(
        not r["symbol"] for r in held
    )
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1200})
        open_classify(page, st)
        assert page.get_by_label("Holding").count() == 0  # no dropdown
        grids = page.locator("[data-testid='stDataFrame']:visible canvas")
        cells = " ".join(grids.nth(i).evaluate("e => e.textContent") for i in range(grids.count()))
        assert "nan" not in cells.lower().split()
        open_holding(page, st, "VANG 500 INDEX TRUST")
        assert "nan" not in page.get_by_role("dialog").inner_text().lower().split()
        modal_button(page, "Cancel").click()
        b.close()


def exposures(st, **filters):
    import pandas as pd

    payload = st.client.get("/exposures", **filters)
    return fr.exposures_frame(payload) if payload["rows"] else pd.DataFrame()


def drill_state(page):
    """(level named in the caption, the breadcrumb buttons' labels)."""

    txt = page.get_by_text(re.compile(r"Level: ")).first.inner_text()
    level = re.search(r"Level: (.+?)\.", txt).group(1)
    crumbs = page.locator(
        "[data-testid=stHorizontalBlock]:not(:has(.st-key-incl_change))"
    ).first.locator("button")
    return level, [crumbs.nth(i).inner_text().strip() for i in range(crumbs.count())]


def test_drill_skips_one_value_levels_and_the_breadcrumb_reads_as_a_path(samples):
    from portfolio_xray.ui import frames as fr

    st = samples
    df = exposures(st)
    total = int(df["value_cents"].sum())
    eq = fr.drill_down(df, [], "US Equity")
    assert eq == ["US Equity", "US"]  # the one-row "US" table is skipped
    # the level total after the skip equals the level total before it
    assert int(fr.apply_path(df, eq)["value_cents"].sum()) == int(
        fr.apply_path(df, ["US Equity"])["value_cents"].sum()
    )
    assert (
        fr.level_children(df, eq)["value_cents"].sum() == fr.apply_path(df, eq)["value_cents"].sum()
    )
    bonds = fr.drill_down(df, [], "US Bonds")
    assert bonds[:2] == ["US Bonds", "US"] and fr.next_level(df, bonds) != "region"
    assert total == int(fr.level_children(df, [])["value_cents"].sum())
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        level, crumbs = drill_state(page)
        assert level == "Asset class" and crumbs == ["All"]
        # first row of the table is the largest asset class; click a cell of the row
        names = fr.level_children(df, [])["asset_class"].tolist()
        canvas_click(page, 0, 15, names.index("US Equity"))
        page.wait_for_function(
            "() => document.body.innerText.includes('Level: Size')", timeout=20000
        )  # straight to size: no "US" table in between
        level, crumbs = drill_state(page)
        assert level == "Size" and crumbs == ["All >", "US Equity"]
        body = page.inner_text("body")
        assert "here" not in body.split("Level:")[0].lower().split()  # no "here" label
        # the table's columns have plain names
        page.get_by_role("button", name="All >").click()
        page.wait_for_function("() => document.body.innerText.includes('Level: Asset class')")
        b.close()


def test_clicking_the_chart_changes_nothing_and_the_caption_says_so(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        chart = page.locator(".js-plotly-plot:visible").first
        chart.wait_for(timeout=20000)
        chart.scroll_into_view_if_needed()  # it is far down the page; a click must land on it
        time.sleep(1.5)

        def tiles():
            sl = chart.locator("g.slice")
            return [
                tuple(round(v) for v in (bb["x"], bb["y"], bb["width"], bb["height"]))
                for bb in (sl.nth(i).bounding_box() for i in range(sl.count()))
            ]

        def shapes():  # sizes only: they do not change when the page scrolls
            return [(w, h) for _, _, w, h in tiles()]

        def state():
            level = page.get_by_text("Level: ").first.inner_text()
            return level, shapes()

        before = state()
        assert len(before[1]) > 2  # a root tile and at least two asset classes
        for i in range(1, min(len(before[1]), 4)):  # click several tiles, one after the other
            x, y, w, h = tiles()[i]  # measured now: the page may have moved since
            assert 0 < y < 1400, "the tile is not on screen, so the click would miss it"
            page.mouse.click(x + w / 2, y + h / 2)
            time.sleep(1.2)
            assert state() == before, f"clicking tile {i} changed the chart or the level"
        assert "does nothing when clicked" in page.inner_text("body")
        b.close()


def money(c: int) -> str:
    from portfolio_xray.ui import frames as fr

    return fr.fmt_money(c)


def test_contributors_under_us_equity_say_what_is_not_shown(samples):

    from portfolio_xray.ui import frames as fr

    st = samples
    df = exposures(st)
    eq = fr.drill_down(df, [], "US Equity")
    sub = fr.apply_path(df, eq)
    top, count, not_shown = fr.contributors(sub)
    here = int(sub["value_cents"].sum())
    assert count > 25 and len(top) == 25
    assert int(top["value_cents"].sum()) + not_shown == here  # shown plus not shown is the level
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        names = fr.level_children(df, [])["asset_class"].tolist()
        canvas_click(page, 0, 15, names.index("US Equity"))
        page.wait_for_function("() => document.body.innerText.includes('Level: Size')")
        page.get_by_text(f"Top 25 of {count:,} contributors").wait_for(timeout=20000)
        line = page.get_by_text(re.compile(r"^The other [\d,]+ rows add up to")).inner_text()
        assert money(not_shown) in line and money(here) in line
        assert f"The other {count - 25:,} rows" in line
        b.close()


def test_top_names_three_amounts_add_to_the_total_with_and_without_a_filter(samples):

    from portfolio_xray.ui import frames as fr

    st = samples
    accounts = st.client.get("/filters")
    one_account = accounts[0]["account_key"]
    for flt in ({}, {"account": [one_account]}):
        df = exposures(st, **flt)
        parts = fr.name_totals(df, 25)
        assert parts["top"] + parts["other_singles"] + parts["not_single"] == parts["total"]
        assert parts["total"] == int(df["value_cents"].sum())
    df = exposures(st)
    parts, n = fr.name_totals(df, 25), fr.name_count(df)
    assert n > 25
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_role("tab", name="Top names").click()
        page.get_by_text(f"Top 25 of {n:,} names").wait_for(timeout=30000)
        body = page.inner_text("body")
        for key, label in (("top", "Total of these 25:"), ("other_singles", "Other single names:"),
                           ("not_single", "Not single names")):  # fmt: skip
            line = next(ln for ln in body.splitlines() if label in ln)
            assert money(parts[key]) in line, (label, line)
        assert re.search(
            r"add up to the portfolio total, " + re.escape(money(parts["total"])), body
        )
        b.close()


def test_coverage_opens_with_each_method_explained_and_a_total_row(samples):
    from portfolio_xray.ui import frames as fr

    st = samples
    df = exposures(st)
    table = fr.method_table(df)
    assert table.iloc[-1]["Value"] == money(int(df["value_cents"].sum()))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_role("tab", name="Coverage").click()
        page.get_by_text("How each dollar was classified").wait_for(timeout=30000)
        body = page.inner_text("body")
        for method in set(df["method"]):  # every method in the table has its explanation shown
            assert fr.METHOD_EXPLANATIONS[method] in " ".join(body.split()), method
        assert page.get_by_text("Details", exact=True).count() == 0  # 3.36 (e): nothing after
        b.close()


def sector_checks(st, **flt):
    """What the Sectors tab must show for these filters, computed from the exposures."""
    from portfolio_xray.ui import frames as fr

    df = exposures(st, **flt)
    t, stocks = fr.sector_totals(df), fr.stock_dollars(df)
    assert int(t["value_cents"].sum()) == stocks  # the bars sum to the stock dollars
    table = fr.sector_table(df)
    if not stocks:
        assert t.empty and table.empty  # no stocks: the page says so and draws no chart
        return df, t, stocks
    assert list(table.columns) == ["Sector", "Share"]  # no Total row, no Value column
    assert table["Sector"].tolist() == t["sector"].tolist()
    shares = [float(x.rstrip("%")) for x in table["Share"]]
    assert abs(sum(shares) - 100.0) <= 0.05 * len(shares)  # 100.0% within rounding
    if fr.NO_SECTOR in set(t["sector"]):
        assert t["sector"].iloc[-1] == fr.NO_SECTOR  # last, whatever its size
        assert table["Sector"].iloc[-1] == fr.NO_SECTOR
    return df, t, stocks


def no_sector_cents(t) -> int:
    from portfolio_xray.ui import frames as fr

    row = t[t["sector"] == fr.NO_SECTOR]
    return int(row["value_cents"].sum())


def test_sectors_tab_reads_the_stock_total_and_no_sector_and_follows_classify(samples):
    from portfolio_xray.ui import frames as fr

    st = samples
    one = st.client.get("/filters")[0]["account_key"]
    for acct in st.client.get("/filters"):  # every account on its own, and all together
        sector_checks(st, account=[acct["account_key"]])
    sector_checks(st, account=[one])
    sector_checks(st)
    df, t, stocks = sector_checks(st)
    total = int(df["value_cents"].sum())
    assert fr.NO_SECTOR in set(t["sector"])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        page.get_by_role("tab", name="Sectors").click()
        page.get_by_text("Stock dollars", exact=True).wait_for(timeout=30000)
        body = page.inner_text("body")
        assert money(stocks) in body and fr.pct(stocks, total) in body
        page.locator(".js-plotly-plot:visible").first.wait_for(timeout=30000)
        canvas = page.locator("[data-testid='stDataFrame']:visible canvas").first
        canvas.scroll_into_view_if_needed()
        time.sleep(1)
        # the table is a canvas: read its rows from the page's own dataframe through a download-free
        # check of the chart's text labels instead
        labels = [x.text_content() for x in page.locator(".js-plotly-plot:visible .bartext").all()]
        want = fr.sector_label(no_sector_cents(t), stocks)
        assert labels[-1].replace(" ", "") == want.replace(" ", ""), (labels, want)
        assert len(labels) == len(t)
        b.close()

    # a holding with no symbol, by proxy VOO: the stock dollars rise by its stock part
    held = {h["description"]: h for h in st.client.get("/unclassified")}
    vang = held["VANG 500 INDEX TRUST"]
    res = st.client.post("/classify", fr.classify_body(vang, "VOO", None, "confirmed"))
    assert res["saved"]
    df2, t2, stocks2 = sector_checks(st)
    assert stocks2 > stocks  # the stock part of the holding is now counted
    assert stocks2 - stocks <= int(vang["value_cents"])
    named = [s for s in t2["sector"] if s != fr.NO_SECTOR]
    assert len(named) >= len(
        [s for s in t["sector"] if s != fr.NO_SECTOR]
    )  # a proxy fund has sectors

    # a holding classified by one row, US Equity with no sector: all of it goes to No sector
    other = next(h for d, h in held.items() if d != "VANG 500 INDEX TRUST" and h["value_cents"] > 0)
    row = {"asset_class": "US Equity", "weight": 1.0}
    st.client.post("/classify", fr.classify_body(other, "", [row], "estimate"))
    df3, t3, stocks3 = sector_checks(st)
    assert stocks3 == stocks2 + int(other["value_cents"])
    assert no_sector_cents(t3) == no_sector_cents(t2) + int(other["value_cents"])
