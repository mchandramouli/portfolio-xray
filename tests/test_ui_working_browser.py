"""Browser tests for task 3.40: a click redraws its own tab, and the page says it is working.
Real engine and web app as separate processes; the web app talks to the engine through a
counting proxy, so the calls it makes are counted here, not read from logs. Expected values come
from the engine's own answers."""

import re
import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import (
    Runs,
    click_grid_row,
    modal_frames,
    modal_press,
    no_error_block,
    non_get,
    open_portfolio,
    press_ok,
    record_modal,
    stack,
    watch_page,
)
from portfolio_xray.bundle import DEFAULT_PATH
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_clicks_browser import click_cell, sector_title
from test_ui_fixes_browser import exposures
from test_ui_saved_browser import NAME, click_saved_row

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

VIEW = {"width": 1280, "height": 720}


def made(tmp_path_factory, ui_env=None):
    data = tmp_path_factory.mktemp("counted") / "data"
    with stack(
        data, env={"PORTFOLIO_BUNDLE": str(DEFAULT_PATH)}, count_calls=True, ui_env=ui_env
    ) as st:
        st.drop(*fx.SAMPLES)
        st.client.post("/sync")
        assert fx.wait_run(st)["status"] == "done"
        yield st


@pytest.fixture
def counted(tmp_path_factory):
    yield from made(tmp_path_factory)


@pytest.fixture
def slowed(tmp_path_factory):
    """The web app waits a second inside each spinner, so a sentence can be seen: Streamlit
    draws a spinner only after half a second, and a real click here is faster than that."""
    yield from made(tmp_path_factory, {"PORTFOLIO_UI_DELAY": "1.0"})


def open_tab(page, st, tab: str) -> None:
    open_portfolio(page, st.url)
    page.get_by_role("tab", name=tab).click()
    no_error_block(page)


def sector_click(page, i: int) -> None:
    """A click on row `i` of the sector table, the pointer put on the grid first."""
    grid = page.locator("[data-testid='stDataFrame']:visible canvas").nth(0)
    grid.scroll_into_view_if_needed()
    at = grid.bounding_box()
    page.mouse.move(at["x"] + 40, at["y"] + 60)
    time.sleep(0.8)
    click_cell(page, 0, 0.1, i)


def save_entry(st) -> None:
    held = {h["description"]: h for h in st.client.get("/unclassified")}
    st.client.post("/classify", fr.classify_body(held[NAME], "VOO", None, "confirmed"))


def settle(page, seconds: float = 2.0) -> None:
    time.sleep(seconds)


# (1) a click redraws its own tab: no /exposures call, at most two fragment runs ----------------
def test_a_sector_click_and_a_saved_row_click_fetch_no_exposures_and_run_the_fragment_twice(
    counted,
):
    st = counted
    save_entry(st)
    df = exposures(st)
    names = fr.sector_totals(df)["sector"].tolist()
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        runs = Runs(page)
        open_tab(page, st, "Sectors")
        settle(page)
        calls, mark = len(st.calls), runs.mark()
        sector_click(page, 0)
        page.get_by_text(sector_title(df, names[0]), exact=True).wait_for(timeout=20000)
        settle(page)
        no_error_block(page)
        assert st.calls_to("/exposures", calls) == 0, "a sector click fetched the exposures"
        full, frag = runs.since(mark)
        assert full == 0 and 1 <= frag <= 2, (full, frag)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        settle(page)
        calls, mark = len(st.calls), runs.mark()
        click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        settle(page)
        no_error_block(page)
        assert st.calls_to("/exposures", calls) == 0, "a saved-row click fetched the exposures"
        full, frag = runs.since(mark)
        assert full == 0 and 1 <= frag <= 2, (full, frag)
        b.close()


# (2) each spinner sentence is seen during its action ------------------------------------------
def seen(page) -> set:
    return set(page.evaluate("() => [...(window.__seen || [])]"))


def wait_seen(page, text: str, timeout: float = 20) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if text in seen(page):
            return
        time.sleep(0.05)
    raise AssertionError(f"{text!r} was never drawn; saw {sorted(seen(page))}")


def test_saving_and_removing_each_say_so_in_the_modal_while_they_work(
    slowed,
):  # "Saving…"/"Removing…": the 3.40b line, now inside the 3.41 modal
    # was also: "Loading…" while a saved row's form is loaded. The form is no longer loaded onto
    # the page: a click opens the modal at once (3.41), so that sentence is gone.
    st = slowed
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        fx.open_classify(page, st)
        settle(page)
        watch_page(page)
        fx.open_holding(page, st, NAME)
        fx.fill_proxy(page, "VOO")
        fx.modal_button(page, "Save").click()
        wait_seen(page, "Saving…")  # 3.40c: a line in the modal, not a spinner
        assert page.locator("[data-testid=stSpinner]").filter(has_text="Saving…").count() == 0
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=30000
        )
        no_error_block(page)
        watch_page(page)
        fx.modal_button(page, "Remove").click()
        wait_seen(page, "Removing…")
        assert page.locator("[data-testid=stSpinner]").filter(has_text="Removing…").count() == 0
        page.get_by_role("dialog").get_by_text(
            f"Removed the saved classification for {NAME}."
        ).wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        b.close()


def test_a_sector_click_says_loading_holdings(slowed):
    st = slowed
    df = exposures(st)
    names = fr.sector_totals(df)["sector"].tolist()
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_tab(page, st, "Sectors")
        settle(page)
        watch_page(page)
        sector_click(page, 0)
        wait_seen(page, "Loading holdings…")
        page.get_by_text(sector_title(df, names[0]), exact=True).wait_for(timeout=20000)
        no_error_block(page)
        b.close()


# (3) the holdings title is drawn in under 800 ms: best of three -------------------------------
def test_after_a_sector_click_the_holdings_title_is_drawn_in_under_800_ms_best_of_three(counted):
    st = counted
    df = exposures(st)
    names = fr.sector_totals(df)["sector"].tolist()
    times = []
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_tab(page, st, "Sectors")
        settle(page)
        watch_page(page)
        for i in (0, 1, 2):
            title = sector_title(df, names[i])
            sector_click(page, i)
            page.wait_for_function("t => window.__t && (t in window.__t)", arg=title, timeout=20000)
            times.append(page.evaluate("t => window.__t[t] - window.__t.down", title))
            no_error_block(page)
            settle(page, 1.5)
        b.close()
    print("SECTOR-CLICK-MS", [round(t) for t in times])
    assert min(times) < 800, times


# (7) after a saved-row click the modal, its entry and its three buttons are drawn together ---
def test_the_modal_the_entry_and_its_buttons_are_drawn_together_after_a_saved_row_click(counted):
    st = counted
    save_entry(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        runs = Runs(page)
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        page.evaluate(
            """() => { window.__at = {};
              const has = () => { const d = document.querySelector('[role=dialog]');
                const t = d ? d.innerText : '';
                const btn = n => !!d && [...d.querySelectorAll('button')]
                  .find(x => x.textContent.trim() === n);
                return {modal: !!d, title: t.includes('VANG 500 INDEX TRUST'),
                  entry: !!d && !!d.querySelector('input[aria-label^=Public]') &&
                    d.querySelector('input[aria-label^=Public]').value === 'VOO',
                  save: btn('Save'), cancel: btn('Cancel'), remove: btn('Remove')}; };
              const scan = () => { const now = performance.now(), h = has();
                for (const k in h) if (h[k] && !(k in window.__at)) window.__at[k] = now; };
              new MutationObserver(scan).observe(document.body,
                {childList: true, subtree: true, characterData: true, attributes: true}); }"""
        )
        mark = runs.mark()
        click_saved_row(page)
        page.wait_for_function("() => window.__at.remove && window.__at.entry", timeout=20000)
        settle(page)
        at = page.evaluate("() => window.__at")
        assert {"modal", "title", "entry", "save", "cancel", "remove"} <= set(at), at
        spread = max(at.values()) - min(at.values())
        assert spread < 300, (spread, at)  # one run's drawing
        full, frag = runs.since(mark)
        assert full == 0 and frag <= 2, (full, frag)
        no_error_block(page)
        b.close()


# (5) after a save and after a remove the other tabs show the new dollars, no reload ------------
def wait_grid_has(page, text: str, timeout: int = 30000) -> None:
    """Wait until the text is on the page: in a visible element, or in the table behind a grid
    (a grid is drawn on a canvas; its cells are read from the table element inside it)."""
    page.wait_for_function(
        """t => document.body.innerText.includes(t) ||
          [...document.querySelectorAll('[data-testid=stDataFrame]')]
            .filter(e => e.offsetParent !== null)
            .some(e => [...e.querySelectorAll('canvas')].some(c => c.textContent.includes(t)))""",
        arg=text, timeout=timeout,
    )  # fmt: skip


def test_after_a_save_and_a_remove_allocation_sectors_and_coverage_show_the_new_dollars(counted):
    st = counted
    before = exposures(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        fx.open_classify(page, st)
        settle(page)
        fx.open_holding(page, st, NAME)
        fx.fill_proxy(page, "VOO")
        fx.modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        after_save = exposures(st)
        stocks = fr.stock_dollars(after_save)
        assert stocks != fr.stock_dollars(before)  # the save moved dollars into stocks
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(stocks))
        no_error_block(page)
        unclassified = int(
            after_save[after_save["asset_class"] == "Unclassified"]["value_cents"].sum()
        )
        page.get_by_role("tab", name="Coverage").click()
        want = fr.method_table(after_save)
        row = want[want["Method"] == "proxy"].iloc[0]["Value"]
        wait_grid_has(page, row)
        no_error_block(page)
        assert unclassified < int(before[before["asset_class"] == "Unclassified"][
            "value_cents"].sum())  # fmt: skip
        page.get_by_role("tab", name="Allocation").click()
        page.wait_for_function(
            "t => document.body.innerText.includes(t)",
            arg=fr.fmt_money(int(after_save["value_cents"].sum())), timeout=30000,
        )  # fmt: skip
        # remove it again: every tab goes back
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        click_saved_row(page)
        fx.modal_button(page, "Remove").click()
        page.get_by_role("dialog").get_by_text(
            f"Removed the saved classification for {NAME}."
        ).wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        back = exposures(st)
        assert fr.stock_dollars(back) == fr.stock_dollars(before)
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(back)))
        no_error_block(page)
        b.close()


# (6) a filter change still redraws every tab; the open sector closes with no dollars ----------
def test_a_filter_change_redraws_every_tab_and_closes_a_sector_with_no_dollars(counted):
    st = counted
    df = exposures(st)
    names = fr.sector_totals(df)["sector"].tolist()
    pair = None  # (sector row, account): the account has stocks, none of them in that sector
    for o in st.client.get("/filters"):
        part = exposures(st, account=[o["account_key"]])
        if fr.stock_dollars(part) == 0:
            continue
        have = set(fr.sector_totals(part)["sector"])
        gone = [i for i, x in enumerate(names) if x not in have]
        if gone:
            pair = (gone[0], o)
            break
    assert pair, "the samples have no account with stocks and a missing sector"
    row, only = pair
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_tab(page, st, "Sectors")
        settle(page)
        sector_click(page, row)
        title = sector_title(df, names[row])
        page.get_by_text(title, exact=True).wait_for(timeout=20000)
        settle(page)
        calls = len(st.calls)
        page.get_by_label("Account", exact=True).first.click()
        page.get_by_role("option", name=only["label"]).click()
        page.keyboard.press("Escape")
        flt = exposures(st, account=[only["account_key"]])
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(flt)))
        settle(page)
        assert st.calls_to("/exposures", calls) >= 1  # a full run: the exposures were fetched
        assert page.get_by_text(title, exact=True).count() == 0  # the open sector closed
        no_error_block(page)
        page.get_by_role("tab", name="Allocation").click()
        want = fr.fmt_money(int(flt["value_cents"].sum()))
        page.wait_for_function("t => document.body.innerText.includes(t)", arg=want, timeout=30000)
        b.close()


# --- 3.40b and 3.40c: Save and Remove work inside a modal ---------------------------------------
# --- 3.41 (was 3.40b and 3.40c): the Classify form is a modal; Save and Remove work inside it ---
HEIGHTS = [720, 900]
OLD = {"width": 1280, "height": 720}


def engine_writes(st) -> int:
    """Every call other than GET the web app has sent, from the proxy."""
    return non_get(st)


def check_modal(frames: list, press: dict, what: str, line: str, result: str) -> dict:
    """The modal (already open) shows its line within 200 ms of the press, there is no moment with
    neither the line nor the result from then until the result, the result is inside the window,
    and the modal stays (with OK) from the result to the end of the recording."""
    first = next((f for f in frames if f[1] and f[2] and f[4]), None)
    res = next((f for f in frames if f[1] and f[3]), None)
    print(
        f"MODAL {what}: line inside at {first[0] if first else None}, result at "
        f"{res[0] if res else None} (inside {res[4] if res else None})"
    )
    assert first is not None, f"{what}: {line!r} was never inside the window in the modal"
    assert first[0] < 200, f"{what}: the modal line came {first[0]:.0f} ms after the press"
    assert res is not None, f"{what}: no result starting {result!r} in the modal"
    assert res[4], f"{what}: the result was drawn outside the window"
    ok = next((f for f in frames if f[1] and f[3] and f[9]), None)
    assert ok is not None and ok[0] - res[0] < 100, f"{what}: no OK button with the result"
    gap, run = 0.0, None
    for f in frames:
        if f[0] < first[0] or f[0] > res[0]:
            continue
        if not (f[1] and f[4] and (f[2] or f[3])):
            run = f[0] if run is None else run
            gap = max(gap, f[0] - run)
        else:
            run = None
    assert gap < 20, f"{what}: {gap:.0f} ms with no modal line or result inside the window"
    assert {f[8] for f in frames} == {"Classify"}, f"{what}: the open tab changed"
    return {"line_at": first[0], "result_at": res[0]}


def scroll_now(page) -> list:
    return page.evaluate("""() => { const m = document.querySelector('[data-testid=stMain]');
        return [m.scrollTop, m.scrollHeight, m.clientHeight]; }""")


def check_scroll_kept(page, before: float, what: str, was_height: int) -> None:
    """When the modal is closed the page is where it was at the click that opened it: scrollTop
    within 5 px, unless the page became shorter and was pulled up to its end."""
    now = scroll_now(page)
    moved = abs(now[0] - before)
    shorter = now[1] < was_height
    clamped = now[0] >= now[1] - now[2] - 1
    print(
        f"SCROLL {what}: at the click {before:.0f}, after OK {now[0]:.0f}, "
        f"page {was_height} to {now[1]}"
    )
    assert moved <= 5 or (shorter and clamped), f"{what}: the page scrolled {moved:.0f} px"


def not_dismissed(page, what: str) -> None:
    """Escape and a click outside the modal do not close it."""
    page.keyboard.press("Escape")
    time.sleep(0.4)
    assert page.locator("[role=dialog]").count() == 1, f"{what}: Escape closed the modal"
    page.mouse.click(4, 4)
    time.sleep(0.4)
    assert page.locator("[role=dialog]").count() == 1, f"{what}: a click outside closed the modal"


def page_height(page) -> int:
    return scroll_now(page)[1]


def act(page, st, button: str, line: str, result: str, what: str, scroll: float, height: int):
    """Press `button` in the open modal and follow it: the line, the result, not dismissed by
    Escape or a click outside, exactly one non-GET call, then OK (which sends none), and the page
    is where it was at the click that opened the modal (`scroll`, `height`: page height then)."""
    before = non_get(st)
    record_modal(page, line, result)
    fx.modal_button(page, button).click()
    page.get_by_role("dialog").get_by_text(re.compile(f"^{re.escape(result)}")).wait_for(
        timeout=40000
    )
    time.sleep(0.6)
    no_error_block(page)
    not_dismissed(page, what)
    assert non_get(st) - before == 1, f"{what}: {non_get(st) - before} non-GET calls"
    times = check_modal(modal_frames(page), modal_press(page), what, line, result)
    press_ok(page)
    assert non_get(st) - before == 1, f"{what}: OK sent another call"
    time.sleep(1.0)
    check_scroll_kept(page, scroll, what, height)
    assert page.locator("[role=dialog]").count() == 0, f"{what}: the modal stayed after OK"
    return times


def open_unclassified(page, st, name: str = NAME):
    """Open the modal for an Unclassified holding; returns (scrollTop at the click, page height)."""
    height = page_height(page)
    scroll = fx.open_holding(page, st, name)
    return scroll, height


@pytest.mark.parametrize("height", HEIGHTS)
def test_save_and_remove_work_in_the_modal_that_is_in_the_window_until_ok(counted, height):
    st = counted  # PORTFOLIO_UI_DELAY is not set: this is what a user sees
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        fx.open_classify(page, st)
        settle(page)
        # a save with a ticker the provider does not know: the holding stays Unclassified
        unknown = f"{NAME} is still Unclassified"
        scroll, tall = open_unclassified(page, st)
        fx.fill_proxy(page, "BND")
        act(page, st, "Save", "Saving…", unknown, "save-unknown", scroll, tall)
        assert page.get_by_text(re.compile(f"^{unknown}")).count() == 1  # the record, once
        no_error_block(page)
        # the same holding with a known ticker replaces that entry
        scroll, tall = open_unclassified(page, st)
        fx.fill_proxy(page, "VOO")
        act(page, st, "Save", "Saving…", f"Classified: {NAME}.", "save", scroll, tall)
        assert page.get_by_text(f"Classified: {NAME}.", exact=True).count() == 1
        assert page.get_by_label("Holding").count() == 0  # no dropdown, no form on the page
        assert page.get_by_label("Public fund ticker to classify it as").count() == 0
        no_error_block(page)
        after = exposures(st)
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(after)))
        no_error_block(page)
        # a save by rows: a saved entry made of rows, opened, status changed, saved
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        tall = page_height(page)
        scroll = click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        assert fx.proxy_box(page).input_value() == "VOO"
        # remove the entry from the modal: Remove is the confirmation
        removed = f"Removed the saved classification for {NAME}."
        act(page, st, "Remove", "Removing…", removed, "remove", scroll, tall)
        assert page.get_by_text(removed).count() == 1  # the record, once
        assert st.client.get("/classifications") == []
        no_error_block(page)
        back = exposures(st)
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(back)))
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("height", HEIGHTS)
def test_a_save_by_rows_is_one_call_and_the_rows_editor_is_in_the_modal(counted, height):
    st = counted
    held = {h["description"]: h for h in st.client.get("/unclassified")}
    rows = [{"asset_class": "US Equity", "weight": 1.0, "region": "US"}]
    st.client.post("/classify", fr.classify_body(held[NAME], None, rows, "confirmed"))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        tall = page_height(page)
        click_saved_row(page)
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("heading", name=NAME, exact=True).wait_for(timeout=20000)
        assert dialog.get_by_role("radio", name="Rows").is_checked()  # the entry is rows
        settle(page, 1.0)
        info = page.evaluate(
            """() => { const d = document.querySelector('[role=dialog]');
              const sc = d.querySelector('.dvn-scroller');
              const heads = [...d.querySelectorAll('canvas')].flatMap(
                c => [...c.querySelectorAll('th')].map(t => t.textContent.trim()));
              const r = d.getBoundingClientRect();
              return {heads, sideways: sc ? sc.scrollWidth - sc.clientWidth : null,
                left: r.left, right: r.right, width: innerWidth}; }"""
        )
        assert info["left"] >= 0 and info["right"] <= info["width"], info
        assert len([h for h in info["heads"] if h]) >= 10, info  # the ten columns are there
        assert info["sideways"] in (None, 0) or info["sideways"] <= 1, info  # no sideways scroll
        fx.modal_button(page, "Cancel").click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
        scroll = click_saved_row(page)
        dialog.get_by_role("heading", name=NAME, exact=True).wait_for(timeout=20000)
        dialog.get_by_label("Status").click()
        page.get_by_role("option", name="estimate").click()
        act(page, st, "Save", "Saving…", f"Classified: {NAME}.", "save-rows", scroll, tall)
        (entry,) = st.client.get("/classifications")
        assert entry["status"] == "estimate" and entry["rows"][0]["asset_class"] == "US Equity"
        b.close()


def test_at_1024_wide_the_modal_is_inside_the_window_and_the_editor_may_scroll(counted):
    st = counted
    held = {h["description"]: h for h in st.client.get("/unclassified")}
    rows = [{"asset_class": "US Equity", "weight": 1.0}]
    st.client.post("/classify", fr.classify_body(held[NAME], None, rows, "confirmed"))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1024, "height": 700})
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        click_saved_row(page)
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("heading", name=NAME, exact=True).wait_for(timeout=20000)
        settle(page, 1.0)
        box = page.evaluate(
            """() => { const r = document.querySelector('[role=dialog]').getBoundingClientRect();
              return [r.left, r.right, r.top, r.bottom, innerWidth, innerHeight]; }"""
        )
        assert box[0] >= 0 and box[1] <= box[4] and box[2] >= 0 and box[3] <= box[5], box
        for name in ("Save", "Remove", "Cancel"):  # nothing is cut off: the buttons are reachable
            btn = fx.modal_button(page, name)
            assert btn.is_visible()
            at = btn.bounding_box()
            assert at["x"] >= 0 and at["x"] + at["width"] <= box[4], (name, at)
        fx.modal_button(page, "Cancel").click()
        b.close()


@pytest.mark.parametrize("height", HEIGHTS)
def test_a_click_on_a_row_shows_the_modal_inside_the_window_within_500_ms(counted, height):
    st = counted
    save_entry(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        names = [fr.clean_text(r["description"]) for r in st.client.get("/unclassified")]
        for what, open_it, title in (
            ("unclassified", lambda: click_grid_row(page, "symbol", 0), names[0]),
            ("saved", lambda: click_saved_row(page), NAME),
        ):
            record_modal(page, "", "")
            open_it()
            page.get_by_role("dialog").get_by_role("heading", name=title, exact=True).wait_for(
                timeout=20000
            )
            settle(page, 0.8)
            frames = modal_frames(page)
            inside = next((f for f in frames if f[1] and f[4]), None)
            print(f"OPEN {what} h={height}: modal inside the window at {inside and inside[0]} ms")
            assert inside is not None and inside[0] < 500, (what, inside)
            assert page.evaluate("() => document.querySelector('[role=dialog]') != null")
            assert {f[8] for f in frames} == {"Classify"}
            fx.modal_button(page, "Cancel").click()
            page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
            settle(page, 1.0)
        b.close()


def test_cancel_sends_nothing_and_the_same_row_opens_the_modal_again(counted):
    st = counted
    save_entry(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=OLD)
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        held_before, saved_before = (
            st.client.get("/unclassified"),
            st.client.get("/classifications"),
        )
        first = fr.clean_text(held_before[0]["description"])
        calls = len(st.calls)
        for opener, title in (
            (lambda: click_grid_row(page, "symbol", 0), first),
            (lambda: click_saved_row(page), NAME),
        ):
            for _ in range(2):  # the second click on the same row opens it again
                tall = page_height(page)
                scroll = opener()
                page.get_by_role("dialog").get_by_role("heading", name=title, exact=True).wait_for(
                    timeout=20000
                )
                fx.modal_button(page, "Cancel").click()
                page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
                no_error_block(page)
                settle(page, 1.0)
                check_scroll_kept(page, scroll, "cancel", tall)
        assert non_get(st, calls) == 0, "Cancel sent a call to the engine"
        assert st.client.get("/unclassified") == held_before
        assert st.client.get("/classifications") == saved_before
        assert page.locator("[data-testid=stDataFrame]:visible").count() >= 2
        b.close()


@pytest.mark.parametrize("height", HEIGHTS)
def test_an_engine_error_is_shown_in_the_modal_and_after_ok_the_form_has_what_was_entered(
    counted, height
):
    st = counted
    save_entry(st)  # something to remove
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        tall = page_height(page)
        # Remove refused: the error is in the modal; after OK the entry is in the modal again
        scroll = click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        st.refuse["/classifications"] = "The saved file is locked."
        st.slow["/classifications"] = 1.0  # the refusal takes a second, so the line can be seen
        act_error(page, st, "Remove", "Removing…", "Not removed: The saved file is locked.",
                  "remove-error")  # fmt: skip
        assert fx.proxy_box(page).input_value() == "VOO"  # the form is back, as it was
        assert page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).count() == 1
        assert len(st.client.get("/classifications")) == 1  # nothing was removed
        st.refuse.clear()
        st.slow.clear()
        # Save refused: the error is in the modal; after OK the typed ticker is in the form
        fx.fill_proxy(page, "VTI")
        st.refuse["/classify"] = "The saved file is locked."
        st.slow["/classify"] = 1.0
        act_error(page, st, "Save", "Saving…", "Not saved: The saved file is locked.", "save-error")
        assert fx.proxy_box(page).input_value() == "VTI"  # what was entered
        assert st.client.get("/classifications")[0]["proxy"] == "VOO"  # unchanged
        st.refuse.clear()
        st.slow.clear()
        # a second try from the same form works, and the page is where it was
        before = non_get(st)
        fx.modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        press_ok(page)
        assert non_get(st) - before == 1
        assert st.client.get("/classifications")[0]["proxy"] == "VTI"
        time.sleep(1.0)
        check_scroll_kept(page, scroll, "after the error", tall)
        no_error_block(page)
        b.close()


def act_error(page, st, button: str, line: str, result: str, what: str) -> None:
    """Like `act`, but the result is an error: the modal follows the same rules, and after OK the
    modal is still open with the form (not closed)."""
    before = non_get(st)
    record_modal(page, line, result)
    fx.modal_button(page, button).click()
    page.get_by_role("dialog").get_by_text(re.compile(f"^{re.escape(result)}")).wait_for(
        timeout=40000
    )
    time.sleep(0.6)
    no_error_block(page)
    not_dismissed(page, what)
    assert non_get(st) - before == 1, f"{what}: {non_get(st) - before} non-GET calls"
    check_modal(modal_frames(page), modal_press(page), what, line, result)
    page.get_by_role("dialog").get_by_role("button", name="OK", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Save", exact=True).wait_for(
        timeout=20000
    )
    assert non_get(st) - before == 1, f"{what}: OK sent another call"
    assert page.get_by_role("dialog").get_by_text(re.compile("^Not (saved|removed)")).count() == 0
    no_error_block(page)


def test_a_stale_outcome_is_cleared_when_the_page_is_loaded_again(counted):
    st = counted
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=OLD)
        fx.open_classify(page, st)
        settle(page)
        fx.open_holding(page, st, NAME)
        fx.fill_proxy(page, "VOO")
        before = non_get(st)
        fx.modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        page.reload()  # the modal is open with its result: the user reloads the page
        fx.open_classify(page, st)
        settle(page)
        assert page.locator("[role=dialog]").count() == 0, "an old modal came back"
        no_error_block(page)
        assert non_get(st) - before == 1  # the reload did not send it again
        b.close()


# --- 3.42 (h): KEEP_SCROLL stops at the user's first scroll after OK ----------------------------
def test_a_scroll_the_user_makes_after_ok_is_not_undone_and_the_page_is_still_kept_without_one(
    counted,
):
    st = counted
    save_entry(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=OLD)
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        tall = page_height(page)
        scroll = click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        fx.modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        time.sleep(0.6)
        # OK, then at once a wheel scroll by the user: the page must end where the user put it
        page.get_by_role("dialog").get_by_role("button", name="OK", exact=True).click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
        page.mouse.move(640, 300)
        page.mouse.wheel(0, -250)  # up: at 720 the page is already at its end
        time.sleep(0.3)
        mid = scroll_now(page)[0]
        time.sleep(2.5)  # longer than the 2 s the script works for
        end = scroll_now(page)[0]
        print(f"WHEEL: click {scroll:.0f}, after the wheel {mid:.0f}, end {end:.0f}")
        assert end < scroll - 100, f"the user's scroll was undone: {scroll:.0f} to {end:.0f}"
        assert abs(end - mid) <= 60, f"the page moved from {mid:.0f} to {end:.0f} on its own"
        no_error_block(page)
        # with no scroll the page is still kept (the 3.41 rule)
        page.mouse.wheel(0, 100)  # the middle of the page, not its end (the end is clamped)
        time.sleep(1.0)
        tall = page_height(page)
        scroll = click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        act(page, st, "Save", "Saving…", f"Classified: {NAME}.", "save-kept", scroll, tall)
        b.close()
