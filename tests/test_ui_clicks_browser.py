"""Browser tests for task 3.36 on the four sample statements with no overrides file: a click on a
row drills or chooses, Classify resets after a save, the Sectors drill-down, the shortened
Coverage tab and the OpenFIGI key text. Real engine and web app as separate processes; skipped
when no Chromium is installed."""

import re
import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import no_error_block, non_get, open_portfolio, press_ok
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_fixes_browser import (
    exposures,
    fill_proxy,
    modal_button,
    open_classify,
    open_holding,
    proxy_box,
)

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
        open_holding(page, st, target)  # a click on a row opens that holding's modal
        fill_proxy(page, "VOO")
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {target}.", exact=True).wait_for(
            timeout=40000
        )
        press_ok(page)  # the result is in the modal until OK; after it the modal is gone
        page.get_by_text(f"Classified: {target}.", exact=True).wait_for(timeout=20000)  # kept once
        body = page.inner_text("body")
        assert ident not in body and f"Saved {ident}" not in body  # no identifier anywhere
        assert "Saved " not in body.replace("Saved classifications", "")  # the heading is allowed
        after = st.client.get("/unclassified")
        assert target not in [r["description"] for r in after]
        # the next holding's modal starts from the defaults: Proxy ticker, confirmed, no ticker
        second = fr.clean_text(after[0]["description"])
        open_holding(page, st, second)
        assert proxy_box(page).input_value() == ""
        assert page.get_by_role("dialog").get_by_role("radio", name="Proxy ticker").is_checked()
        assert page.get_by_role("dialog").get_by_label("Status").input_value() == "confirmed"
        # pressing Save at once saves nothing: a sentence in the modal, no call to the engine
        calls = len(st.calls)
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(re.compile("Enter a proxy ticker")).wait_for(
            timeout=20000
        )
        time.sleep(1)
        assert non_get(st, calls) == 0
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
        open_holding(page, st, first)
        fill_proxy(page, "ZZZZNOSUCH")
        time.sleep(0.8)
        modal_button(page, "Save").click()
        line = page.get_by_role("dialog").get_by_text(
            re.compile(rf"^{re.escape(first)} is still Unclassified: ")
        )
        line.wait_for(timeout=40000)
        assert "Classified:" not in line.first.inner_text()
        press_ok(page)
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
        # sort by name: the header click sorts and drills nowhere
        click_header(page, 0, 0.15)
        time.sleep(3)
        assert level_text(page).startswith("Level: Asset class")
        # then a click on the first row shown drills into that row, one level only
        first_by_name = sorted(names, key=str.lower)[0]
        click_cell(page, 0, 0.5, 0)
        want = f"Level: {level_of(df, first_by_name)}"
        page.wait_for_function("t => document.body.innerText.includes(t)", arg=want, timeout=20000)
        assert level_text(page).startswith(want)
        crumbs = page.locator(
            "[data-testid=stHorizontalBlock]:not(:has(.st-key-incl_change))"
        ).first.locator("button")
        assert [crumbs.nth(i).inner_text().strip() for i in range(crumbs.count())][:2] == [
            "All >",
            first_by_name,
        ]
        # back to the top, sort the other way (a second click on the header): the first row
        # shown is now the last by name
        page.get_by_role("button", name="All >").click()
        page.wait_for_function("() => document.body.innerText.includes('Level: Asset class')")
        click_header(page, 0, 0.15)
        click_header(page, 0, 0.15)
        time.sleep(3)
        assert level_text(page).startswith("Level: Asset class")
        click_cell(page, 0, 0.5, 0)
        last_by_name = sorted(names, key=str.lower)[-1]
        want = f"Level: {level_of(df, last_by_name)}"
        page.wait_for_function("t => document.body.innerText.includes(t)", arg=want, timeout=20000)
        crumbs = page.locator(
            "[data-testid=stHorizontalBlock]:not(:has(.st-key-incl_change))"
        ).first.locator("button")
        assert crumbs.nth(1).inner_text().strip() == last_by_name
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
        page.get_by_text(f"Holdings in {sector} are listed below.", exact=True).wait_for(
            timeout=20000
        )
        page.wait_for_function(
            "t => [...document.querySelectorAll('th')].some(h => h.textContent === t)",
            arg=f"Sector: {sector}", timeout=20000,
        )  # fmt: skip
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


def click_header(page, table: int, col_frac: float) -> None:
    """One click on the header of the column `col_frac` of the way across the n-th table."""
    time.sleep(1.2)
    canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(table)
    canvas.scroll_into_view_if_needed()
    time.sleep(0.3)
    box = canvas.bounding_box()
    page.mouse.click(box["x"] + box["width"] * col_frac, box["y"] + 17)


def header_row(page, table: int) -> list[str]:
    """The header texts of the n-th grid as drawn, read from the table element inside its
    canvas (the arrow is part of the text)."""
    canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(table)
    return canvas.evaluate("e => [...e.querySelectorAll('th')].map(t => t.textContent.trim())")


def click_and_see_sort(page, table: int, col_frac: float, header: str, up: bool | None = None):
    """Click a header (in its left part: the right end is Streamlit's own menu button) and wait
    until the grid shows an arrow on that header and on no other. `up` is the expected
    direction when the test knows it. Fails, with the header row, when the click did not sort.
    Returns the header row. Waiting for the arrow also means the next click never lands while
    the grid is being drawn again, which loses it."""
    click_header(page, table, col_frac)
    want = None if up is None else fr.ARROWS[up].strip()
    end = time.monotonic() + 12
    row = header_row(page, table)
    while time.monotonic() < end:
        row = header_row(page, table)
        arrows = [h for h in row if h.endswith(tuple(a.strip() for a in fr.ARROWS.values()))]
        if (
            len(arrows) == 1
            and arrows[0].startswith(header)
            and (want is None or arrows[0].endswith(want))
        ):
            return row
        time.sleep(0.25)
    raise AssertionError(f"a click at {col_frac} on {header!r} did not sort: {row}")


@pytest.mark.parametrize("col_frac", [0.15, 0.5, 0.85], ids=["name", "value", "share"])
def test_one_header_click_on_allocation_sorts_and_does_not_drill(samples, col_frac):
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, samples.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        click_header(page, 0, col_frac)  # no row click
        time.sleep(3)  # long enough for a rerun to have happened
        assert level_text(page).startswith("Level: Asset class")
        crumbs = page.locator(
            "[data-testid=stHorizontalBlock]:not(:has(.st-key-incl_change))"
        ).first.locator("button")
        assert [crumbs.nth(i).inner_text().strip() for i in range(crumbs.count())] == ["All"]
        b.close()


CLASSIFY_HEADERS = [  # (header, a click in its left part)
    ("symbol", 0.03), ("cusip", 0.14), ("description", 0.32), ("value", 0.58), ("reason", 0.80),
]  # fmt: skip


def test_a_header_click_on_classify_opens_no_modal_and_sorting_reorders_the_rows(samples):
    # was: a header click did not change the holding in the dropdown below. With no dropdown
    # (3.41) the check is that a header click opens no modal; the sort checks are unchanged.
    # The old end of the test, a row click after a sort chooses the row shown, is now a click
    # that opens the modal titled with the row shown.
    held = samples.client.get("/unclassified")
    names = [fr.clean_text(r["description"]) for r in held]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, samples)
        # each of the five headers: a click sorts (an arrow on it and on no other) and no modal
        # opens; a second click on the same header reverses it
        for header, col in CLASSIFY_HEADERS:
            first = fr.click_sort(None, header, fr.CLASSIFY_COLUMNS)[
                1
            ]  # text A-Z, number big-first
            click_and_see_sort(page, 0, col, header, up=first)
            assert page.locator("[role=dialog]").count() == 0, f"a click on {header} opened it"
            click_and_see_sort(page, 0, col, header, up=not first)  # the second click reverses it
            assert page.locator("[role=dialog]").count() == 0
        # sort by description (a click, then a second for descending); the row clicked is the
        # first row shown, and the modal is for it
        for hdr_clicks, want in (
            (1, sorted(names, key=str.lower)[0]),
            (2, sorted(names, key=str.lower)[-1]),
        ):
            page.reload()
            page.get_by_role("tab", name="Classify").click(timeout=40000)
            page.get_by_text("Click a row to classify that holding.").wait_for(timeout=40000)
            for n in range(hdr_clicks):
                click_and_see_sort(page, 0, 0.32, "description", up=(n == 0))
            click_cell(page, 0, 0.26, 0)
            page.get_by_role("dialog").get_by_role("heading", name=want).wait_for(timeout=20000)
            modal_button(page, "Cancel").click()
            page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
        b.close()


def test_a_header_click_on_sectors_opens_nothing_and_sorting_reorders(samples):
    df = exposures(samples)
    t = fr.sector_totals(df)
    names = [s for s in t["sector"].tolist()]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        sector_view(page, samples)
        page.locator(".js-plotly-plot:visible").first.wait_for(timeout=30000)
        for col in (0.1, 0.78):
            click_header(page, 0, col)
            time.sleep(2.5)
            assert page.get_by_text(re.compile(r"holdings in |^Holdings in ")).count() == 0
            assert page.get_by_text(re.compile(r"^Sector: ")).count() == 0
        # sort by name, A to Z: the first row shown is the alphabetically first sector, and a
        # click on it opens that sector (and nothing else)
        named = sorted((x for x in names if x != fr.NO_SECTOR), key=str.lower)
        click_header(page, 0, 0.1)
        time.sleep(2.5)
        assert page.get_by_text(re.compile(r"holdings in |^Holdings in ")).count() == 0
        click_cell(page, 0, 0.1, 0)
        _, count, _ = fr.sector_holdings(df, named[0])
        page.get_by_text(fr.sector_holdings_title(named[0], count), exact=True).wait_for(
            timeout=20000
        )
        b.close()


def rows_by_value(df, level_path=()):
    t = fr.level_children(df, list(level_path))
    return t["asset_class"].tolist(), t["value_cents"].tolist()


def test_sorting_allocation_by_name_and_value_in_both_directions_and_filters_survive(samples):
    st = samples
    df = exposures(st)
    kids = fr.level_children(df, [])
    names = kids["asset_class"].tolist()
    by_name = sorted(names, key=str.lower)
    by_value = sorted(zip(kids["value_cents"], kids["asset_class"], strict=True))
    smallest = by_value[0][1]
    flt = st.client.get("/filters")[0]["account_type"]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)

        def crumb_after_click(header_col, header_clicks, row, expect_name):
            for _ in range(header_clicks):
                click_header(page, 0, header_col)
            time.sleep(2.5)
            assert level_text(page).startswith("Level: Asset class")
            click_cell(page, 0, 0.5, row)
            want = f"Level: {level_of(df, expect_name)}"
            page.wait_for_function(
                "t => document.body.innerText.includes(t)", arg=want, timeout=20000
            )
            crumbs = page.locator(
                "[data-testid=stHorizontalBlock]:not(:has(.st-key-incl_change))"
            ).first.locator("button")
            assert [crumbs.nth(i).inner_text().strip() for i in range(crumbs.count())][:2] == [
                "All >",
                expect_name,
            ]
            page.get_by_role("button", name="All >").click()  # the level changed: default order
            page.wait_for_function("() => document.body.innerText.includes('Level: Asset class')")
            time.sleep(1.5)

        crumb_after_click(0.15, 1, 0, by_name[0])  # name once: first alphabetically
        crumb_after_click(0.15, 2, 0, by_name[-1])  # name twice: last alphabetically
        crumb_after_click(0.5, 2, 0, smallest)  # value twice: the smallest
        crumb_after_click(0.5, 1, 0, by_value[-1][1])  # value once: the largest
        # after a drill and back the order is the default again: the first row is the largest
        click_cell(page, 0, 0.5, 0)
        page.wait_for_function(
            "t => document.body.innerText.includes(t)",
            arg=f"Level: {level_of(df, names[0])}", timeout=20000,
        )  # fmt: skip
        b.close()
    assert flt  # the filter check follows


def test_a_filter_set_before_sorting_is_still_set_after(samples):
    # was: a sidebar filter; now the selection in the modal and the "Included:" line (4.5)
    from test_ui_filter_modal_browser import apply, choose, line, open_it

    st = samples
    acct = st.client.get("/filters")[0]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_text("Level: ").first.wait_for(timeout=40000)
        open_it(page)
        choose(page, "Account type", acct["account_type"])
        apply(page)
        time.sleep(3)
        before = line(page)
        assert before.startswith("Included: 1 account type · ")
        click_header(page, 0, 0.5)
        time.sleep(3)
        assert line(page) == before
        b.close()


def test_classify_sort_by_value_then_first_row_shows_that_holding(samples):
    held = samples.client.get("/unclassified")
    low = min(r["value_cents"] for r in held)
    high = max(r["value_cents"] for r in held)
    assert low != high  # the two orders differ, so a table left in its default order fails
    smallest = [fr.clean_text(r["description"]) for r in held if r["value_cents"] == low]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, samples)
        click_and_see_sort(page, 0, 0.58, "value", up=False)  # the first click: largest first
        click_and_see_sort(page, 0, 0.58, "value", up=True)  # the second: smallest first
        assert page.locator("[role=dialog]").count() == 0  # a header click opens no modal
        click_cell(page, 0, 0.26, 0)  # was: the Holding dropdown follows; now the modal's title
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("heading").first.wait_for(timeout=20000)
        assert dialog.get_by_role("heading").first.inner_text() in smallest
        b.close()


def test_sectors_no_sector_stays_last_under_every_sort_and_there_is_no_total_row(samples):
    df = exposures(samples)
    t = fr.sector_totals(df)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        sector_view(page, samples)
        time.sleep(2)
        assert header_row(page, 0)[:2] == ["Sector", "Share"]  # two columns
        for col in (0.1, 0.1, 0.78, 0.78):
            click_header(page, 0, col)
            time.sleep(2)
            rows = (
                page.locator("[data-testid='stDataFrame']:visible canvas")
                .nth(0)
                .evaluate(
                    "e => [...e.querySelectorAll('tbody tr')]"
                    ".map(r => r.querySelector('td').textContent.trim())"
                )
            )
            assert "Total" not in rows and len(rows) == len(t), rows  # no Total row
            assert rows[-1] == t["sector"].iloc[-1]  # No sector stays last
        b.close()


def sector_title(df, sector: str) -> str:
    _, count, _ = fr.sector_holdings(df, sector)
    return fr.sector_holdings_title(sector, count)


SECTOR_HEADERS = [("Sector", 0.1), ("Share", 0.78)]


def test_the_open_sector_survives_every_header_click(samples):
    df = exposures(samples)
    names = [x for x in fr.sector_totals(df)["sector"].tolist() if x != fr.NO_SECTOR]
    sector, other = "Technology", next(x for x in names if x != "Technology")
    assert sector in names
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        sector_view(page, samples)
        page.locator(".js-plotly-plot:visible").first.wait_for(timeout=30000)
        click_cell(page, 0, 0.1, fr.sector_totals(df)["sector"].tolist().index(sector))
        title = sector_title(df, sector)
        page.get_by_text(title, exact=True).wait_for(timeout=20000)
        table_before = (
            page.locator("[data-testid='stDataFrame']:visible canvas")
            .nth(1)
            .evaluate("e => e.innerText")
        )
        for header, col in SECTOR_HEADERS:
            first = fr.click_sort(None, header, fr.SECTOR_COLUMNS)[1]
            for n in range(2):  # each header twice: the first direction, then the reverse
                click_and_see_sort(page, 0, col, header, up=first if n == 0 else not first)
                assert page.get_by_text(title, exact=True).count() == 1, (header, n)
                assert page.get_by_text(f"Sector: {sector}", exact=True).count() >= 1
        now = (
            page.locator("[data-testid='stDataFrame']:visible canvas")
            .nth(1)
            .evaluate("e => e.innerText")
        )
        assert now == table_before  # the same holdings table
        # a click on another sector replaces it (the table is sorted by Share now: find the row)
        shown = header_row(page, 0)
        assert any(h.startswith("Share") for h in shown)
        rows = (
            page.locator("[data-testid='stDataFrame']:visible canvas")
            .nth(0)
            .evaluate(
                "e => [...e.querySelectorAll('tbody tr')]"
                ".map(r => r.querySelector('td').textContent.trim())"
            )
        )
        click_cell(page, 0, 0.1, rows.index(other))
        page.get_by_text(sector_title(df, other), exact=True).wait_for(timeout=20000)
        assert page.get_by_text(title, exact=True).count() == 0
        b.close()


def test_three_sector_clicks_in_a_row_each_scroll_to_the_holdings_and_a_sort_does_not(samples):
    df = exposures(samples)
    t = fr.sector_totals(df)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 700})
        sector_view(page, samples)
        main = page.locator("[data-testid=stMain]").first
        for i in (0, 1, 2):
            main.evaluate("e => e.scrollTo(0, 0)")
            click_cell(page, 0, 0.1, i)
            sector = t["sector"].iloc[i]
            head = page.get_by_text(sector_title(df, sector), exact=True)
            head.wait_for(timeout=20000)
            page.wait_for_function(
                "t => { const h = [...document.querySelectorAll('h3')]"
                ".find(x => x.textContent.trim() === t); const r = h && h.getBoundingClientRect();"
                " return r && r.top >= 0 && r.top < 200; }",
                arg=sector_title(df, sector), timeout=10000,
            )  # fmt: skip  # the title is in the window, near its top
        canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(0)
        main.evaluate("e => e.scrollTo(0, 0)")
        top = canvas.bounding_box()["y"]
        main.evaluate("(e, y) => e.scrollTo(0, y)", top - 250)  # the table well inside the window
        time.sleep(1)
        box = canvas.bounding_box()
        page.mouse.move(box["x"] + 40, box["y"] + 60)  # onto the grid first: a click on a grid
        time.sleep(2.5)  # that was just drawn again is lost
        before = main.evaluate("e => e.scrollTop")
        page.mouse.click(box["x"] + box["width"] * 0.1, box["y"] + 17)  # a header click: a sort
        page.wait_for_function(
            "() => [...document.querySelectorAll('th')].some(h => h.textContent.includes('▲'))",
            timeout=15000,
        )  # the arrow is drawn: the grid sorted
        time.sleep(2)
        assert main.evaluate("e => e.scrollTop") == before
        b.close()


def test_one_company_is_one_row_and_identifiers_sharing_a_name_stay_apart_on_the_samples(samples):
    from collections import defaultdict

    df = fr.with_holding(exposures(samples))
    stock = df[df["asset_class"].isin(fr.STOCK_CLASSES)]
    by_name = defaultdict(set)
    for sid, name in zip(stock["security_id"], stock["underlying_name"], strict=True):
        if fr.clean_text(sid):
            by_name[fr.clean_text(name)].add(sid)
    pairs = {n: ids for n, ids in by_name.items() if len(ids) > 1}
    print(f"SHARED-SPELLINGS {len(pairs)}")
    for name, ids in pairs.items():  # two identifiers with one spelling are two holdings
        keys = {fr.holding_key(i, name) for i in ids}
        assert len(keys) == len(ids), name
    # every level of the drill: no identifier is in two rows of one table
    sub = df[df["asset_class"] == "US Equity"]
    path = fr.effective_path(sub, [])
    top, count, not_shown = fr.contributors(sub)
    assert int(top["value_cents"].sum()) + not_shown == int(sub["value_cents"].sum())
    ident = stock[stock["security_id"].notna()]
    assert ident.groupby("holding")["security_id"].nunique().max() == 1  # one identifier each
    assert ident.groupby("security_id")["holding"].nunique().max() == 1  # one holding each
    assert path is not None
    # the Technology holdings: distinct identifiers plus names with none
    tech = stock[stock["sector"] == "Technology"]
    want = (
        tech["security_id"].dropna().nunique()
        + tech[tech["security_id"].isna()]["underlying_name"].nunique()
    )
    _, n, _ = fr.sector_holdings(df, "Technology")
    assert n == want
    # the portfolio's biggest company: its Contributors row equals the sum of its exposure rows
    best = ident.groupby("security_id")["value_cents"].sum().idxmax()
    rows = ident[ident["security_id"] == best]
    allrows = df[df["asset_class"].isin(fr.STOCK_CLASSES)]
    top_all, _, _ = fr.contributors(allrows)
    mine = top_all[top_all["holding"] == fr.holding_key(best, "")]
    assert len(mine) == 1 and int(mine["value_cents"].iloc[0]) == int(rows["value_cents"].sum())
    order = {m: i for i, m in enumerate(fr.METHODS)}
    want_methods = ", ".join(sorted(set(rows["method"]), key=lambda m: order[m]))
    assert mine["methods"].iloc[0] == want_methods


def test_the_contributors_table_has_the_new_columns_and_the_title_counts_holdings(samples):
    df = fr.with_holding(exposures(samples))
    _, count, _ = fr.contributors(fr.apply_path(df, fr.effective_path(df, [])))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, samples.url)
        page.get_by_text(fr.contributors_title(count), exact=True).wait_for(timeout=30000)
        page.wait_for_function(
            "() => [...document.querySelectorAll('th')]"
            ".some(h => h.textContent === 'Held through')",
            timeout=20000,
        )
        heads = page.evaluate("[...document.querySelectorAll('th')].map(h => h.textContent)")
        assert ["Holding", "Held through", "Method", "Value", "Share"] == [
            h for h in heads if h in ("Holding", "Held through", "Method", "Value", "Share")
        ][-5:]
        assert "Source holding" not in heads[-6:]
        b.close()


def title_in_window(page, title: str) -> bool:
    return page.evaluate(
        "t => { const h = [...document.querySelectorAll('h3')]"
        ".find(x => x.textContent.trim() === t); const r = h && h.getBoundingClientRect();"
        " return !!r && r.top >= 0 && r.top < 200; }",
        title,
    )


def wait_scroll_settled(page) -> None:
    """The scroll to the holdings is smooth (3.40): wait until the page has stopped moving, so a
    later reset to the top is not mixed with the end of the motion."""
    page.wait_for_function(
        """() => { const m = document.querySelector('[data-testid=stMain]');
          const now = m.scrollTop, last = window.__lastTop; window.__lastTop = now;
          return last !== undefined && last === now; }""",
        polling=250, timeout=10000,
    )  # fmt: skip


def wait_title_in_window(page, title: str) -> None:
    page.wait_for_function(
        "t => { const h = [...document.querySelectorAll('h3')]"
        ".find(x => x.textContent.trim() === t); const r = h && h.getBoundingClientRect();"
        " return !!r && r.top >= 0 && r.top < 200; }",
        arg=title, timeout=10000,
    )  # fmt: skip


def test_the_scroll_happens_once_per_click_and_no_redraw_without_a_click_scrolls(samples):
    df = exposures(samples)
    t = fr.sector_totals(df)
    names = t["sector"].tolist()
    a, b_ = names[0], names[1]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": 720})
        sector_view(page, samples)
        main = page.locator("[data-testid=stMain]").first

        def click_sector(i: int) -> None:
            main.evaluate("e => e.scrollTo(0, 0)")
            click_cell(page, 0, 0.1, i)
            wait_title_in_window(page, sector_title(df, names[i]))
            wait_scroll_settled(page)

        click_sector(0)
        title = sector_title(df, a)
        # 1. a name typed in the filter modal, then Enter: the page stays where it is
        from test_ui_filter_modal_browser import open_it

        main.evaluate("e => e.scrollTo(0, 0)")
        open_it(page)
        field = page.get_by_label("Save this selection as")
        field.fill("scroll probe")
        field.press("Enter")
        time.sleep(3)
        assert main.evaluate("e => e.scrollTop") == 0, "typing in the modal scrolled the page"
        page.keyboard.press("Escape")
        time.sleep(1.5)
        # 2. another tab and back
        page.get_by_role("tab", name="Allocation").click()
        time.sleep(1.5)
        main.evaluate("e => e.scrollTo(0, 0)")
        page.get_by_role("tab", name="Sectors").click()
        time.sleep(3)
        assert main.evaluate("e => e.scrollTop") == 0, "a tab switch scrolled the page"
        # 3. a sort, with the table well inside the window
        canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(0)
        top = canvas.bounding_box()["y"] + main.evaluate("e => e.scrollTop")
        main.evaluate("(e, y) => e.scrollTo(0, y)", top - 250)
        time.sleep(1)
        box = canvas.bounding_box()
        page.mouse.move(box["x"] + 40, box["y"] + 60)
        time.sleep(2.5)
        before = main.evaluate("e => e.scrollTop")
        page.mouse.click(box["x"] + box["width"] * 0.1, box["y"] + 17)
        page.wait_for_function(
            "() => [...document.querySelectorAll('th')].some(h => h.textContent.includes('▲'))",
            timeout=15000,
        )
        time.sleep(2.5)
        assert main.evaluate("e => e.scrollTop") == before, "a sort scrolled the page"
        assert page.get_by_text(title, exact=True).count() == 1  # the sector stayed open

        # the sort changed the row order: find each sector's row as drawn
        def row_of(name: str) -> int:
            for _ in range(40):  # the grid is drawn again after a click: wait for its rows
                rows = (
                    page.locator("[data-testid='stDataFrame']:visible canvas")
                    .nth(0)
                    .evaluate(
                        "e => [...e.querySelectorAll('tbody tr')]"
                        ".map(r => r.querySelector('td').textContent.trim())"
                    )
                )
                if name in rows:
                    return rows.index(name)
                time.sleep(0.25)
            raise AssertionError((name, rows))

        # 4. a click on the sector that is open scrolls again; so does a click on another
        for step, name in enumerate((a, b_, a, a, b_)):
            main.evaluate("e => e.scrollTo(0, 0)")
            row = row_of(name)
            grid = page.locator("[data-testid='stDataFrame']:visible canvas").nth(0)
            grid.scroll_into_view_if_needed()
            at = grid.bounding_box()
            page.mouse.move(at["x"] + 40, at["y"] + 60)  # onto the new grid first
            time.sleep(0.8)
            click_cell(page, 0, 0.1, row)
            try:
                wait_title_in_window(page, sector_title(df, name))
                wait_scroll_settled(page)
            except Exception as e:  # say which click it was
                raise AssertionError(
                    f"no scroll after click {step} on {name!r}: row {row}, "
                    f"scrollTop {main.evaluate('e => e.scrollTop')}, "
                    f"title shown {page.get_by_text(sector_title(df, name), exact=True).count()}"
                ) from e
        no_error_block(page)
        b.close()
