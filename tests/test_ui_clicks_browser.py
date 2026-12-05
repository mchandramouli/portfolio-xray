"""Browser tests for task 3.36 on the four sample statements with no overrides file: a click on a
row drills or chooses, Classify resets after a save, the Sectors drill-down, the shortened
Coverage tab and the OpenFIGI key text. Real engine and web app as separate processes; skipped
when no Chromium is installed."""

import re
import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import open_portfolio
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_fixes_browser import exposures, open_classify

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

VIEW = {"width": 1400, "height": 1400}
samples = fx.samples  # the shared fixture: the four samples imported, no overrides


def level_text(page) -> str:
    return page.get_by_text(re.compile(r"Level: ")).first.inner_text()


def click_cell(page, table: int, col_frac: float, row: int) -> None:
    """Click the cell `col_frac` of the way across the n-th table, in body row `row`."""
    time.sleep(1.2)
    canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(table)
    canvas.scroll_into_view_if_needed()
    time.sleep(0.3)
    box = canvas.bounding_box()
    page.mouse.click(box["x"] + box["width"] * col_frac, box["y"] + 35 + 35 * row + 17)


def level_of(df, name: str) -> str:
    """The level the page names after a click on `name` at the top level."""
    return fr.LEVEL_LABELS[fr.next_level(df, fr.drill_down(df, [], name))]


def test_classify_after_a_save_is_back_to_its_defaults_and_save_again_saves_nothing(samples):
    st = samples
    held = st.client.get("/unclassified")
    names = [fr.clean_text(r["description"]) for r in held]
    target = "VANG 500 INDEX TRUST"
    row = names.index(target)
    ident = fr.clean_text(held[row]["symbol"]) or fr.clean_text(held[row]["cusip"])
    assert ident and row < 8, "the holding must be on screen without scrolling the table"
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        click_cell(page, 0, 0.5, row)  # a click on a cell of the row chooses that holding
        page.wait_for_function(
            "t => [...document.querySelectorAll('input[aria-label=Holding]')]"
            ".some(i => i.value.includes(t))",
            arg=target, timeout=20000,
        )  # fmt: skip
        page.get_by_label("Public fund ticker to classify it as").fill("VOO")
        page.keyboard.press("Enter")
        time.sleep(0.8)
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_text(f"Classified: {target}.", exact=True).wait_for(timeout=40000)
        body = page.inner_text("body")
        assert ident not in body and "Saved " not in body  # no identifier anywhere
        after = st.client.get("/unclassified")
        assert target not in [r["description"] for r in after]
        # the form is back to its defaults: first holding, Proxy ticker, confirmed, empty ticker
        first = fr.clean_text(after[0]["description"])
        assert first in page.get_by_label("Holding").input_value()
        assert page.get_by_label("Public fund ticker to classify it as").input_value() == ""
        assert page.get_by_role("radio", name="Proxy ticker").is_checked()
        assert page.get_by_label("Status").input_value() == "confirmed"
        # pressing Save again at once saves nothing
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_text(re.compile("Enter a proxy ticker")).wait_for(timeout=20000)
        assert st.client.get("/unclassified") == after
        b.close()


def test_a_still_unclassified_save_names_the_holding_by_description(samples):
    st = samples
    held = st.client.get("/unclassified")
    first = fr.clean_text(held[0]["description"])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        page.get_by_label("Public fund ticker to classify it as").fill("ZZZZNOSUCH")
        page.keyboard.press("Enter")
        time.sleep(0.8)
        page.get_by_role("button", name="Save", exact=True).click()
        line = page.get_by_text(re.compile(rf"^{re.escape(first)} is still Unclassified: "))
        line.wait_for(timeout=40000)
        assert "Classified:" not in line.first.inner_text()
        b.close()


def test_the_first_click_after_load_drills_every_time(samples):
    st = samples
    df = exposures(st)
    top = fr.level_children(df, [])["asset_class"].tolist()[0]
    want = f"Level: {level_of(df, top)}"
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for wait in (0, 0, 0, 0, 0, 2, 2, 2, 2, 2):  # straight after load, and after two seconds
            page = b.new_page(viewport=VIEW)
            open_portfolio(page, st.url)
            page.get_by_text("Level: ").first.wait_for(timeout=40000)
            page.locator("[data-testid='stDataFrame']:visible canvas").first.wait_for(timeout=20000)
            time.sleep(wait)
            click_cell(page, 0, 0.5, 0)  # the Value cell of the first row, as the first action
            page.wait_for_function(
                "t => document.body.innerText.includes(t)", arg=want, timeout=8000
            )
            page.close()
        b.close()


def test_a_click_on_us_equity_reaches_size_and_a_sorted_table_drills_into_the_row_shown(samples):
    st = samples
    df = exposures(st)
    names = fr.level_children(df, [])["asset_class"].tolist()
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        assert "click a row" in page.inner_text("body")
        click_cell(page, 0, 0.5, names.index("US Equity"))
        page.wait_for_function(
            "() => document.body.innerText.includes('Level: Size')", timeout=20000
        )
        page.get_by_role("button", name="All >").click()
        page.wait_for_function("() => document.body.innerText.includes('Level: Asset class')")
        # sort by name (click the first column's header), then click the first row shown
        time.sleep(1.5)
        canvas = page.locator("[data-testid='stDataFrame']:visible canvas").first
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        page.mouse.click(box["x"] + box["width"] * 0.1, box["y"] + 17)  # the header: sort
        time.sleep(1)
        first_by_name = sorted(names)[0]
        click_cell(page, 0, 0.5, 0)
        page.wait_for_function(
            "t => document.body.innerText.includes(t)",
            arg=f"Level: {level_of(df, first_by_name)}",
            timeout=20000,
        )
        crumbs = page.locator("[data-testid=stHorizontalBlock]").first.locator("button")
        assert crumbs.last.inner_text().strip() == first_by_name
        b.close()


def sector_view(page, st):
    open_portfolio(page, st.url)
    page.get_by_role("tab", name="Sectors").click()
    page.get_by_role("heading", name="Sectors").wait_for(timeout=40000)


def test_sectors_caption_is_above_the_chart_and_a_click_lists_the_sectors_holdings(samples):
    st = samples
    df = exposures(st)
    t = fr.sector_totals(df)
    sector = "Technology"
    assert sector in t["sector"].tolist()
    bar = int(t.loc[t["sector"] == sector, "value_cents"].iloc[0])
    top, count, not_shown = fr.sector_holdings(df, sector)
    assert count > 25 and sum(top["value_cents"]) + not_shown == bar  # to the cent
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        sector_view(page, st)
        caption = page.get_by_text(re.compile("^Stocks are the US Equity")).first
        caption.wait_for(timeout=10000)
        assert (
            caption.bounding_box()["y"]
            < page.locator(".js-plotly-plot:visible").first.bounding_box()["y"]
        )
        click_cell(page, 0, 0.1, t["sector"].tolist().index(sector))
        page.get_by_text(f"Top 25 of {count:,} holdings in {sector}", exact=True).wait_for(
            timeout=20000
        )
        assert page.get_by_text(f"Sector: {sector}", exact=True).count() >= 1
        body = page.inner_text("body")
        assert fr.fmt_money(not_shown) in body and fr.fmt_money(bar) in body
        assert page.get_by_text(f"Holdings in {sector}", exact=True).count() == 0
        b.close()


def test_sector_holdings_shares_are_of_the_sector_and_no_sector_is_clickable(samples):
    st = samples
    df = exposures(st)
    t = fr.sector_totals(df)
    for sector in t["sector"]:
        top, count, not_shown = fr.sector_holdings(df, sector)
        bar = int(t.loc[t["sector"] == sector, "value_cents"].iloc[0])
        assert int(top["value_cents"].sum()) + not_shown == bar
        assert top["Share"].iloc[0] == fr.pct(int(top["value_cents"].iloc[0]), bar)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        sector_view(page, st)
        assert fr.NO_SECTOR in t["sector"].tolist()
        click_cell(page, 0, 0.1, t["sector"].tolist().index(fr.NO_SECTOR))
        _, count, _ = fr.sector_holdings(df, fr.NO_SECTOR)
        title = (
            f"Top 25 of {count:,} holdings in {fr.NO_SECTOR}"
            if count > 25
            else f"Holdings in {fr.NO_SECTOR}"
        )
        page.get_by_text(title, exact=True).wait_for(timeout=20000)
        b.close()


def test_coverage_is_the_line_the_table_and_the_legend_and_nothing_else(samples):
    st = samples
    df = exposures(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_role("tab", name="Coverage").click()
        page.get_by_text(
            "This table shows how each dollar of your portfolio was classified."
        ).wait_for(timeout=20000)
        panel = (
            page.get_by_role("tabpanel")
            .filter(has=page.get_by_text("This table shows how each dollar"))
            .first
        )
        text = panel.inner_text()
        assert text.index("The legend under it explains each method.") < text.index("Unclassified")
        for gone in ("Details", "Review queue", "Unclassified:", "Estimates:", "held after"):
            assert gone not in text, gone
        shown = [m for m in fr.METHODS if m in set(df["method"])]
        legend = panel.locator("li")
        assert legend.count() == len(shown)
        for method, li in zip(shown, [legend.nth(i) for i in range(len(shown))], strict=True):
            assert li.inner_text().startswith(method)
        # nothing after the legend: the last element of the tab is the last legend line
        last_y = legend.last.bounding_box()["y"]
        others = panel.locator(
            "[data-testid='stDataFrame'], [data-testid='stAlert'], h2, h3, button"
        )
        assert all(others.nth(i).bounding_box()["y"] < last_y for i in range(others.count()))
        b.close()


def test_the_openfigi_key_text_has_no_speed_claim_and_a_save_says_where_it_went(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        page.goto(st.url)
        page.get_by_role("link", name="App settings").click()
        page.get_by_text("OpenFIGI key (optional)").wait_for(timeout=30000)
        block = page.get_by_text(re.compile("^The app works without a key")).first.inner_text()
        assert "10" not in block and "faster first run" not in block
        assert "register free at openfigi.com" in block
        page.locator("input[aria-label='OpenFIGI key']").fill("ABCDEFGH-1234")
        page.get_by_role("button", name="Save key").click()
        page.get_by_text(
            re.compile(r"^Saved in your (data folder|computer's keychain)\.")
        ).wait_for(timeout=20000)
        b.close()
