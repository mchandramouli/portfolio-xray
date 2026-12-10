"""Browser tests for task 3.40: a click redraws its own tab, and the page says it is working.
Real engine and web app as separate processes; the web app talks to the engine through a
counting proxy, so the calls it makes are counted here, not read from logs. Expected values come
from the engine's own answers."""

import re
import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import Runs, no_error_block, open_portfolio, press_ok, stack, watch_page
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
        page.get_by_text(f"Changing the saved classification for {NAME}.").wait_for(timeout=20000)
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


def test_saving_removing_and_loading_each_say_so_while_they_work(
    slowed,
):  # "Saving…"/"Removing…": 3.40b line
    st = slowed
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        fx.open_classify(page, st)  # waits for the form
        settle(page)
        watch_page(page)
        page.get_by_label(
            "Holding"
        ).scroll_into_view_if_needed()  # at 720 high it is below the fold
        time.sleep(0.5)
        fx.pick_holding(page, NAME)
        box = page.get_by_label("Public fund ticker to classify it as")
        box.fill("VOO")
        box.press("Enter")
        page.get_by_role("button", name="Save", exact=True).click()
        wait_seen(page, "Saving…")  # 3.40c: a line in the modal, not a spinner
        assert page.locator("[data-testid=stSpinner]").filter(has_text="Saving…").count() == 0
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        # a click on the saved row: "Loading…" while the form is loaded
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        watch_page(page)
        click_saved_row(page)
        wait_seen(page, "Loading…")
        page.get_by_text(f"Changing the saved classification for {NAME}.").wait_for(timeout=30000)
        no_error_block(page)
        # Remove: "Removing…" while the engine reclassifies
        page.get_by_text(f"Yes, remove the saved classification for {NAME}").click()
        remove = page.get_by_role("button", name="Remove")
        for _ in range(40):
            if remove.is_enabled():
                break
            time.sleep(0.25)
        watch_page(page)
        remove.click()
        wait_seen(page, "Removing…")  # 3.40c: a line in the modal, not a spinner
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


# (7) after a saved-row click the tick box, the "Selected:" line and Remove are in the first
# redraw that shows the loaded form ---------------------------------------------------------
def test_the_tick_the_selected_line_and_remove_are_drawn_with_the_loaded_form(counted):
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
              const has = () => ({
                form: document.body.innerText.includes('Changing the saved classification for'),
                selected: document.body.innerText.includes('Selected: '),
                tick: document.body.innerText.includes('Yes, remove the saved classification'),
                remove: !![...document.querySelectorAll('button')]
                  .find(x => x.textContent.trim() === 'Remove'),
              });
              const scan = () => { const now = performance.now(), h = has();
                for (const k in h) if (h[k] && !(k in window.__at)) window.__at[k] = now; };
              new MutationObserver(scan).observe(document.body,
                {childList: true, subtree: true, characterData: true}); }"""
        )
        mark = runs.mark()
        click_saved_row(page)
        page.wait_for_function("() => window.__at.remove && window.__at.tick", timeout=20000)
        settle(page)
        at = page.evaluate("() => window.__at")
        assert {"form", "selected", "tick", "remove"} <= set(at), at
        # the form, the line, the tick and Remove all appear within one run's drawing (the
        # elements of one run arrive within a few tens of milliseconds), and the whole thing
        # takes at most the two fragment runs the click is allowed
        spread = max(at.values()) - min(at.values())
        assert spread < 300, (spread, at)
        full, frag = runs.since(mark)
        assert full == 0 and frag <= 2, (full, frag)
        assert page.get_by_text(f"Selected: {NAME}.", exact=True).count() == 1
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
        fx.pick_holding(page, NAME)
        box = page.get_by_label("Public fund ticker to classify it as")
        box.fill("VOO")
        box.press("Enter")
        page.get_by_role("button", name="Save", exact=True).click()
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
        page.get_by_text(f"Yes, remove the saved classification for {NAME}").click()
        remove = page.get_by_role("button", name="Remove")
        for _ in range(40):
            if remove.is_enabled():
                break
            time.sleep(0.25)
        remove.click()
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
HEIGHTS = [720, 900]
WRITES = ("/classify", "/classifications")


def engine_writes(st) -> int:
    """POST /classify plus DELETE /classifications the web app has sent, from the proxy."""
    return sum(
        1 for m, p in st.calls if (m, p) in (("POST", "/classify"), ("DELETE", "/classifications"))
    )


def check_modal(frames: list, press: dict, what: str, height: int, line: str, result: str) -> dict:
    """The modal is inside the window within 200 ms of the press with its line, there is no
    moment with neither the line nor the result in it from then until the result, the result is
    drawn inside the window, and the modal stays (with OK) from the result to the end of the
    recording. Returns the times."""
    first = next((f for f in frames if f[1] and f[2] and f[4]), None)
    res = next((f for f in frames if f[1] and f[3]), None)
    print(
        f"MODAL {what} h={height}: line inside at {first[0] if first else None}, result at "
        f"{res[0] if res else None} (inside {res[4] if res else None}), scroll at press "
        f"{press['scroll']:.0f}, button top {press['btnTop']:.0f}"
    )
    assert first is not None, f"{what}: {line!r} was never inside the window in a modal"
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


HEADING_TOP = """() => { const h = [...document.querySelectorAll('h3')]
    .find(x => x.textContent.trim() === 'Saved classifications');
  return h ? h.getBoundingClientRect().top : null; }"""


def check_scroll_kept(page, press: dict, what: str, heading_before) -> None:
    """When the modal is closed the page is where it was at the press: scrollTop within 5 px,
    unless the page became shorter and was pulled up to its end."""
    now = page.evaluate("""() => { const m = document.querySelector('[data-testid=stMain]');
        return [m.scrollTop, m.scrollHeight, m.clientHeight]; }""")
    heading_after = page.evaluate(HEADING_TOP)
    moved = abs(now[0] - press["scroll"])
    shorter = now[1] < press["pageHeight"]
    clamped = now[0] >= now[1] - now[2] - 1
    print(
        f"SCROLL {what}: at press {press['scroll']:.0f}, after OK {now[0]:.0f}, page "
        f"{press['pageHeight']:.0f} to {now[1]}, heading on screen {heading_before} to "
        f"{heading_after}"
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


def press_as_a_person(page, button) -> None:
    """Bring the button into view the way a person scrolls to it: into the middle of the window,
    not to the top of the page; let the page settle, then press it."""
    button.evaluate("e => e.scrollIntoView({block: 'center'})")
    time.sleep(0.8)
    button.click()


def fill_form(page, ticker: str) -> None:
    page.get_by_label("Holding").scroll_into_view_if_needed()
    time.sleep(0.5)
    fx.pick_holding(page, NAME)
    box = page.get_by_label("Public fund ticker to classify it as")
    box.fill(ticker)
    box.press("Enter")


def act(page, st, button, line: str, result: str, what: str, height: int) -> dict:
    """Press `button` as a person would and follow the modal: its line, its result, not
    dismissed by Escape or a click outside, exactly one engine write, then OK. Returns the
    times; the page is where it was at the press when OK has closed the modal."""
    from browser_helpers import modal_frames, modal_press, press_ok, record_modal

    before = engine_writes(st)
    record_modal(page, line, result)
    button.evaluate("e => e.scrollIntoView({block: 'center'})")
    time.sleep(0.8)
    heading_before = page.evaluate(HEADING_TOP)
    button.click()
    page.get_by_role("dialog").get_by_text(re.compile(f"^{re.escape(result)}")).wait_for(
        timeout=40000
    )
    time.sleep(0.6)
    no_error_block(page)
    not_dismissed(page, what)
    assert engine_writes(st) - before == 1, f"{what}: {engine_writes(st) - before} engine writes"
    frames = modal_frames(page)
    times = check_modal(frames, modal_press(page), what, height, line, result)
    press_ok(page)
    assert engine_writes(st) - before == 1, f"{what}: OK sent another write"
    time.sleep(1.0)
    check_scroll_kept(page, modal_press(page), what, heading_before)
    assert page.locator("[role=dialog]").count() == 0, f"{what}: the modal stayed after OK"
    return times


@pytest.mark.parametrize("height", HEIGHTS)
def test_save_and_remove_work_in_a_modal_that_is_in_the_window_until_ok(counted, height):
    st = counted  # PORTFOLIO_UI_DELAY is not set: this is what a user sees
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        fx.open_classify(page, st)
        settle(page)
        # a save with a ticker the provider does not know: the holding stays Unclassified
        fill_form(page, "BND")
        unknown = f"{NAME} is still Unclassified"
        save = page.get_by_role("button", name="Save", exact=True)
        act(page, st, save, "Saving…", unknown, "save-unknown", height)
        assert page.get_by_text(re.compile(f"^{unknown}")).count() == 1  # the record, once
        no_error_block(page)
        # the same holding with a known ticker replaces that entry
        fill_form(page, "VOO")
        save = page.get_by_role("button", name="Save", exact=True)
        act(page, st, save, "Saving…", f"Classified: {NAME}.", "save", height)
        assert page.get_by_text(f"Classified: {NAME}.", exact=True).count() == 1
        assert page.get_by_label("Public fund ticker to classify it as").input_value() == ""
        assert page.get_by_role("radio", name="Proxy ticker").is_checked()
        no_error_block(page)
        # the other tabs have the new dollars (computed from the engine)
        after = exposures(st)
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(after)))
        no_error_block(page)
        # remove the entry from the page
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        click_saved_row(page)
        page.get_by_text(f"Yes, remove the saved classification for {NAME}").click()
        remove = page.get_by_role("button", name="Remove")
        for _ in range(40):
            if remove.is_enabled():
                break
            time.sleep(0.25)
        removed = f"Removed the saved classification for {NAME}."
        act(page, st, remove, "Removing…", removed, "remove", height)
        assert page.get_by_text(removed).count() == 1  # the record, once
        assert st.client.get("/classifications") == []
        no_error_block(page)
        back = exposures(st)
        page.get_by_role("tab", name="Sectors").click()
        wait_grid_has(page, fr.fmt_money(fr.stock_dollars(back)))
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("height", HEIGHTS)
def test_an_engine_error_is_shown_in_the_modal_and_after_ok_the_form_is_as_it_was(counted, height):
    st = counted
    save_entry(st)  # something to remove
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1280, "height": height})
        open_tab(page, st, "Classify")
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=30000)
        settle(page, 2.5)
        # Remove refused: the error is in the modal; after OK the tick and the form stay
        click_saved_row(page)
        page.get_by_text(f"Yes, remove the saved classification for {NAME}").click()
        remove = page.get_by_role("button", name="Remove")
        for _ in range(40):
            if remove.is_enabled():
                break
            time.sleep(0.25)
        st.refuse["/classifications"] = "The saved file is locked."
        st.slow["/classifications"] = 1.0  # the refusal takes a second, so the line can be seen
        act(
            page,
            st,
            remove,
            "Removing…",
            "Not removed: The saved file is locked.",
            "remove-error",
            height,
        )
        assert page.get_by_text("Not removed").count() == 0  # nothing is left on the page
        assert page.get_by_text(f"Changing the saved classification for {NAME}.").count() == 1
        assert page.get_by_role("button", name="Remove").is_enabled()  # the tick is still ticked
        assert len(st.client.get("/classifications")) == 1  # nothing was removed
        st.refuse.clear()
        st.slow.clear()
        # Save refused: the error is in the modal; after OK the typed ticker stays
        box = page.get_by_label("Public fund ticker to classify it as")
        box.fill("VTI")
        box.press("Enter")
        st.refuse["/classify"] = "The saved file is locked."
        st.slow["/classify"] = 1.0
        act(
            page,
            st,
            page.get_by_role("button", name="Save", exact=True),
            "Saving…",
            "Not saved: The saved file is locked.",
            "save-error",
            height,
        )
        assert page.get_by_text("Not saved").count() == 0
        assert page.get_by_label("Public fund ticker to classify it as").input_value() == "VTI"
        assert st.client.get("/classifications")[0]["proxy"] == "VOO"  # unchanged
        no_error_block(page)
        b.close()


def test_a_stale_outcome_is_cleared_when_the_page_is_loaded_again(counted):

    st = counted
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        fx.open_classify(page, st)
        settle(page)
        fill_form(page, "VOO")
        before = engine_writes(st)
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.").wait_for(timeout=40000)
        page.reload()  # the modal is open with its result: the user reloads the page
        fx.open_classify(page, st)
        settle(page)
        assert page.locator("[role=dialog]").count() == 0, "an old modal came back"
        no_error_block(page)
        assert engine_writes(st) - before == 1  # the reload did not send it again
        b.close()
