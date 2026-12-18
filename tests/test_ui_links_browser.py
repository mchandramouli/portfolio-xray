"""Browser tests for task 4.6b: "Change" and "Set" are drawn as links (the theme's link colour,
underlined) and Portfolio's "Included:" line is larger. Real engine and web app, on the samples.
The two colours are those of a real markdown link in each theme (Streamlit 1.67.0)."""

import pytest

import test_ui_projection_browser as pj
from browser_helpers import no_error_block, open_portfolio
from test_ui_browser import SHELLS, playwright_sync
from test_ui_projection_browser import VIEWS, dialog, open_view, settled

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

samples = pj.samples
COLOUR = {"light": "rgb(36, 79, 180)", "dark": "rgb(133, 184, 248)"}
PLAN_LINKS = ["proj_c_start", "proj_c_mix", "proj_c_people", "proj_c_savings", "proj_c_w"]

STYLE = """k => { const p = document.querySelector('.st-key-' + k + ' button p');
  const s = getComputedStyle(p); const r = document.querySelector('.st-key-' + k + ' button')
  .getBoundingClientRect(); return {colour: s.color, line: s.textDecorationLine,
  middle: (r.top + r.bottom) / 2}; }"""


def link_style(page, key):
    return page.evaluate(STYLE, key)


def tab_to(page, key) -> None:
    """Tab until the focus is inside the link's button (at most 60 presses)."""
    for _ in range(60):
        page.keyboard.press("Tab")
        if page.evaluate(f"() => !!document.activeElement.closest('.st-key-{key}')"):
            return
    raise AssertionError(f"the focus never reached {key}")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_link_is_drawn_in_the_theme_link_colour_underlined(samples, scheme):
    st = samples
    st.client.post("/saved-filters", {"name": "Mine", "accounts": [st.client.get("/filters")[0]
                                                                   ["account_key"]]})  # fmt: skip
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_portfolio(page, st.url)
            settled(page)
            assert page.locator("[data-testid=stSidebar]").count() == 0
            got = link_style(page, "incl_change")
            assert got["colour"] == COLOUR[scheme] and "underline" in got["line"], got
            page.get_by_role("link", name="Projection", exact=True).click()
            page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
            settled(page)
            for key in PLAN_LINKS:
                got = link_style(page, key)
                assert got["colour"] == COLOUR[scheme] and "underline" in got["line"], (key, got)
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
            no_error_block(page)
            page.close()
        b.close()
    assert COLOUR["light"] != COLOUR["dark"]


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_portfolios_line_is_larger_and_change_sits_on_its_middle(samples, scheme):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_portfolio(page, st.url)
            settled(page)
            size = page.evaluate(
                "() => getComputedStyle(document.querySelector('.st-key-incl_line p')).fontSize"
            )
            body = page.evaluate(  # body text: the first ordinary paragraph outside the line
                """() => getComputedStyle([...document.querySelectorAll(
                '[data-testid=stMain] [data-testid=stMarkdownContainer] p')]
                .find(p => !p.closest('.st-key-incl_line') && p.innerText.trim())).fontSize"""
            )
            assert (size, body) == ("20px", "14px"), (size, body)
            line_middle = page.evaluate(
                """() => { const r = document.querySelector('.st-key-incl_line p')
                .getBoundingClientRect(); return (r.top + r.bottom) / 2; }"""
            )
            assert abs(line_middle - link_style(page, "incl_change")["middle"]) <= 4
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
            no_error_block(page)
            page.close()
        b.close()


def test_each_link_opens_its_modal_by_click_and_by_tab_then_enter(samples):
    st = samples
    st.client.post("/saved-filters", {"name": "Mine", "accounts": [st.client.get("/filters")[0]
                                                                   ["account_key"]]})  # fmt: skip
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_portfolio(page, st.url)
        settled(page)
        page.locator(".st-key-incl_change button").click()
        dialog(page).get_by_role("heading", name="Accounts included").wait_for(timeout=20000)
        page.keyboard.press("Escape")
        dialog(page).wait_for(state="detached", timeout=20000)
        settled(page)
        tab_to(page, "incl_change")
        page.keyboard.press("Enter")
        dialog(page).get_by_role("heading", name="Accounts included").wait_for(timeout=20000)
        page.keyboard.press("Escape")
        dialog(page).wait_for(state="detached", timeout=20000)
        settled(page)
        no_error_block(page)
        page.close()
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        for key in PLAN_LINKS:
            page.locator(f".st-key-{key} button").click()
            dialog(page).wait_for(timeout=20000)
            page.keyboard.press("Escape")
            dialog(page).wait_for(state="detached", timeout=20000)
            settled(page)
            tab_to(page, key)
            page.keyboard.press("Enter")
            dialog(page).wait_for(timeout=20000)
            page.keyboard.press("Escape")
            dialog(page).wait_for(state="detached", timeout=20000)
            settled(page)
            no_error_block(page)
        b.close()
