"""Browser tests for task 4.5: Portfolio's filters in a modal opened from the "Included:" line,
no sidebar on any view. A real engine and web app as separate processes, through the counting
proxy, on the four samples. Expected numbers come from the engine's own answers."""

import time

import pytest
from playwright.sync_api import expect

import test_ui_projection_browser as pj
from browser_helpers import no_error_block, open_portfolio
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_clicks_browser import click_cell
from test_ui_projection_browser import VIEWS, settled

samples = pj.samples
pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

TABS = ["Allocation", "Sectors", "Top names", "Overlap", "Coverage", "Classify"]


def cents(answer: dict) -> int:
    i = answer["columns"].index("value_cents")
    return sum(r[i] for r in answer["rows"])


def total(st, **flt) -> str:
    return fr.fmt_money(cents(st.client.get("/exposures", **flt)))


def line(page) -> str:
    return (
        page.locator("[data-testid=stMarkdownContainer]")
        .filter(has_text="Included:")
        .first.inner_text()
        .strip()
    )


def dialog(page):
    return page.get_by_role("dialog")


def open_it(page):
    page.get_by_role("button", name="Change", exact=True).click()
    dialog(page).get_by_role("heading", name="Accounts included").wait_for(timeout=30000)
    settled(page)


def gone(page):
    dialog(page).wait_for(state="detached", timeout=30000)
    settled(page)
    no_error_block(page)


def choose(page, label: str, option: str) -> None:
    """Add one value to a box. The open list is drawn outside the dialog; a click on the
    dialog's heading closes it before any button under it is pressed."""
    dialog(page).get_by_label(label, exact=True).click()
    page.get_by_role("option", name=option, exact=True).click()
    page.locator("[role=dialog] h2").click()  # by css: an open list hides the dialog's roles
    settled(page)


def clear_all(page):
    """The modal's own button, not the "Clear all" a box carries for its tags."""
    return dialog(page).locator("[data-testid=stBaseButton-secondary]").filter(has_text="Clear all")


def tags(page):
    return dialog(page).locator("[data-tag]")


def press_clear(page) -> None:
    clear_all(page).click()
    expect(tags(page)).to_have_count(0, timeout=20000)
    settled(page)


def pick_saved(page, name: str, boxes: int) -> None:
    """Choose a saved filter in the dropdown and wait for it to fill `boxes` values."""
    dialog(page).get_by_label("Saved filter", exact=True).click()
    page.get_by_role("option", name=name, exact=True).click()
    expect(tags(page)).to_have_count(boxes, timeout=20000)
    settled(page)


def apply(page) -> None:
    dialog(page).get_by_role("button", name="Apply", exact=True).click()
    gone(page)


def want(st, n: int, what: str, **flt) -> str:
    m = len(st.client.get("/filters"))
    return f"Included: {what} · {n} of {m} accounts · {total(st, **flt)}"


def value_here(page):
    return page.locator("[data-testid=stMetricValue]").first


def test_no_sidebar_anywhere_and_the_line_on_opening(samples):
    st = samples
    opts = st.client.get("/filters")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            for scheme in ("light", "dark"):
                page = b.new_page(viewport=view, color_scheme=scheme)
                page.goto(st.url)
                page.get_by_role("button", name="Go to Portfolio").click(timeout=30000)
                page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
                settled(page)
                assert line(page) == want(st, len(opts), "All accounts")
                assert [t.strip() for t in page.get_by_role("tab").all_inner_texts()] == TABS
                for name in ("Portfolio", "Projection", "Import", "App settings",
                             "Account settings"):  # fmt: skip
                    page.get_by_role("link", name=name, exact=True).click()
                    settled(page)
                    assert page.locator("[data-testid=stSidebar]").count() == 0, name
                no_error_block(page)
                page.close()
        b.close()


def test_closing_leaves_it_and_apply_changes_the_line_and_every_tab(samples):
    st = samples
    opts = st.client.get("/filters")
    a = opts[0]
    base = want(st, len(opts), "All accounts")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_portfolio(page, st.url)
        settled(page)
        here = value_here(page).inner_text()
        for how in ("escape", "x"):
            open_it(page)
            choose(page, "Account", a["label"])
            if how == "escape":
                page.keyboard.press("Escape")
            else:
                dialog(page).get_by_role("button", name="Close").click()
            gone(page)
            assert line(page) == base and value_here(page).inner_text() == here
        open_it(page)  # it opens with the view's selection: nothing was kept
        assert dialog(page).get_by_label("Account", exact=True).count() == 1
        assert dialog(page).locator("[data-tag]").count() == 0
        before = len(st.calls)
        choose(page, "Account", a["label"])
        apply(page)
        n = len([o for o in opts if o["account_key"] == a["account_key"]])
        one = want(st, n, "1 account", account=[a["account_key"]])
        assert line(page) == one
        page.wait_for_function(
            "w => document.querySelector('[data-testid=stMetricValue]')?.textContent.trim() === w",
            arg=total(st, account=[a["account_key"]]), timeout=30000,
        )  # fmt: skip
        assert any(
            "account=" in str(c) or c[1] == "/exposures" for c in st.calls[before:]
        )  # the engine was asked for the one account
        for tab in TABS[1:5]:  # Sectors, Top names, Overlap, Coverage draw from the same frame
            page.get_by_role("tab", name=tab, exact=True).click()
            settled(page)
            no_error_block(page)
            assert line(page) == one  # the line is above every tab
        # one account and one institution: the counts
        open_it(page)
        choose(page, "Institution", a["institution"])
        apply(page)
        assert line(page).startswith("Included: 1 account, 1 institution · ")
        b.close()


def test_a_saved_filter_is_saved_named_chosen_changed_cleared_and_deleted(samples):
    st = samples
    opts = st.client.get("/filters")
    a, c = opts[0], opts[1]
    keys = [a["account_key"], c["account_key"]]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_portfolio(page, st.url)
        settled(page)
        open_it(page)
        assert dialog(page).get_by_label("Saved filter", exact=True).count() == 0  # none yet
        save = dialog(page).get_by_role("button", name="Save", exact=True)
        assert save.is_disabled()  # no name, nothing selected
        choose(page, "Account", a["label"])
        choose(page, "Account", c["label"])
        assert save.is_disabled()  # still no name
        dialog(page).get_by_label("Save this selection as").fill("Pair")
        dialog(page).get_by_label("Save this selection as").press("Enter")
        settled(page)
        before = len(st.bodies)
        save.click()
        gone(page)
        posts = [x for x in st.bodies[before:] if x[1] == "/saved-filters"]
        assert len(posts) == 1
        assert st.client.get("/saved-filters") == [
            {"name": "Pair", "accounts": keys, "account_types": [], "institutions": []}
        ]
        in_pair = [o for o in opts if o["account_key"] in keys]
        pair = want(st, len(in_pair), "Pair", account=keys)
        assert line(page) == pair  # saving applied it and the name shows
        # reopened: the dropdown is there; choosing it fills the boxes, Apply keeps the name
        open_it(page)
        drop = dialog(page).get_by_label("Saved filter", exact=True)
        assert drop.input_value() == "(none)"
        press_clear(page)
        pick_saved(page, "Pair", 2)
        apply(page)
        assert line(page) == pair
        # one more value: the counts, not the name
        open_it(page)
        choose(page, "Institution", a["institution"])
        apply(page)
        assert line(page).startswith("Included: 2 accounts, 1 institution · ")
        # Clear all, then Apply: all accounts
        open_it(page)
        press_clear(page)
        apply(page)
        assert line(page) == want(st, len(opts), "All accounts")
        # delete: off until ticked; deleting the applied one keeps the selection, shows counts
        open_it(page)
        pick_saved(page, "Pair", 2)
        apply(page)
        assert line(page) == pair
        open_it(page)
        pick_saved(page, "Pair", 2)
        gonebtn = dialog(page).get_by_role("button", name="Delete saved filter", exact=True)
        assert gonebtn.is_disabled()
        dialog(page).get_by_text("Yes, delete Pair").click()
        settled(page)
        expect(gonebtn).to_be_enabled(timeout=20000)
        gonebtn.click()
        gone(page)
        assert st.client.get("/saved-filters") == []
        assert line(page).startswith("Included: 2 accounts · ")
        open_it(page)  # the last one deleted: the dropdown is gone
        assert dialog(page).get_by_label("Saved filter", exact=True).count() == 0
        page.keyboard.press("Escape")
        gone(page)
        b.close()


def test_a_replaced_name_and_a_refused_save(samples):
    st = samples
    opts = st.client.get("/filters")
    a, c = opts[0], opts[1]
    st.client.post("/saved-filters", {"name": "Old", "accounts": [a["account_key"]],
                                      "account_types": [], "institutions": []})  # fmt: skip
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_portfolio(page, st.url)
        settled(page)
        open_it(page)
        pick_saved(page, "Old", 1)
        apply(page)
        assert line(page).startswith("Included: Old · ")
        # a name that exists is replaced
        open_it(page)
        choose(page, "Account", c["label"])
        dialog(page).get_by_label("Save this selection as").fill("Old")
        dialog(page).get_by_label("Save this selection as").press("Enter")
        settled(page)
        dialog(page).get_by_role("button", name="Save", exact=True).click()
        gone(page)
        (only,) = st.client.get("/saved-filters")
        assert only["name"] == "Old" and set(only["accounts"]) >= {c["account_key"]}
        # a refused save shows its sentence in the modal, saves nothing and stays open
        st.refuse["/saved-filters"] = "That name cannot be used."
        open_it(page)
        dialog(page).get_by_label("Save this selection as").fill("Another")
        dialog(page).get_by_label("Save this selection as").press("Enter")
        settled(page)
        dialog(page).get_by_role("button", name="Save", exact=True).click()
        dialog(page).get_by_text("That name cannot be used.").wait_for(timeout=20000)
        assert [f["name"] for f in st.client.get("/saved-filters")] == ["Old"]
        page.keyboard.press("Escape")
        gone(page)
        b.close()


def test_nothing_matches_keeps_the_line_and_a_way_back(samples):
    st = samples
    opts = st.client.get("/filters")
    a = opts[0]
    other = next(o["institution"] for o in opts if o["institution"] != a["institution"])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_portfolio(page, st.url)
        settled(page)
        open_it(page)
        choose(page, "Account", a["label"])
        choose(page, "Institution", other)
        apply(page)
        m = len(opts)
        assert line(page) == f"Included: 1 account, 1 institution · 0 of {m} accounts · $0.00"
        page.get_by_text(fr.NOTHING_MATCHES).wait_for(timeout=20000)
        open_it(page)  # Change still opens the modal; clearing brings everything back
        press_clear(page)
        apply(page)
        assert line(page) == want(st, m, "All accounts")
        assert page.get_by_text(fr.NOTHING_MATCHES).count() == 0
        b.close()


def test_a_change_of_selection_resets_the_drill_and_it_holds_through_projection(samples):
    st = samples
    opts = st.client.get("/filters")
    a = opts[0]
    top = f"Level: {fr.LEVEL_LABELS[fr.LEVELS[0]]}"
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1400})
        open_portfolio(page, st.url)
        settled(page)
        page.get_by_text(top, exact=False).first.wait_for(timeout=30000)
        click_cell(page, 0, 0.1, 0)
        page.wait_for_function("t => !document.body.innerText.includes(t)", arg=top, timeout=20000)
        click_cell(page, 0, 0.1, 0)
        time.sleep(1.5)
        open_it(page)
        choose(page, "Account", a["label"])
        apply(page)
        page.get_by_text(top, exact=False).first.wait_for(timeout=30000)  # back at the top
        one = line(page)
        assert one.startswith("Included: 1 account · ")
        page.get_by_role("link", name="Projection", exact=True).click()
        page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
        page.get_by_role("link", name="Portfolio", exact=True).click()
        page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
        settled(page)
        assert line(page) == one
        assert value_here(page).inner_text() == total(st, account=[a["account_key"]])
        b.close()


MEASURE = """() => {
  const d = document.querySelector('[role=dialog]'), r = d.getBoundingClientRect();
  const chain = [];
  for (let e = d; e; e = e.parentElement) chain.push(e);
  const all = [...chain, ...d.querySelectorAll('*'), document.scrollingElement];
  const moved = all.filter(e => e && (e.scrollTop !== 0 || e.scrollLeft !== 0) &&
    (e === document.scrollingElement || /auto|scroll/.test(getComputedStyle(e).overflowY) ||
     /auto|scroll/.test(getComputedStyle(e).overflowX))).length;
  const scrolls = [d, ...d.querySelectorAll('*')].filter(e => {
    const o = getComputedStyle(e);
    return (e.scrollHeight > e.clientHeight + 1 && /auto|scroll/.test(o.overflowY)) ||
           (e.scrollWidth > e.clientWidth + 1 && /auto|scroll/.test(o.overflowX));
  }).length;
  const buttons = {};
  for (const b of d.querySelectorAll('button')) {
    const t = (b.innerText || '').trim();
    if (['Apply', 'Clear all', 'Save', 'Delete saved filter'].includes(t))
      buttons[t] = b.getBoundingClientRect().bottom;
  }
  return {top: r.top, bottom: r.bottom, moved, scrolls, buttons, inner: innerHeight,
          sideways: document.documentElement.scrollWidth > innerWidth};
}"""


def assert_inside(page, view, with_saved: bool) -> None:
    m = page.evaluate(MEASURE)
    h = view["height"]
    assert m["top"] >= 0 and m["bottom"] <= h, (view, m)
    assert m["moved"] == 0 and m["scrolls"] == 0 and not m["sideways"], (view, m)
    want = ["Apply", "Clear all", "Save"] + (["Delete saved filter"] if with_saved else [])
    assert sorted(m["buttons"]) == sorted(want), m
    assert all(0 <= v <= h for v in m["buttons"].values()), (view, m)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_modal_is_inside_the_window_with_and_without_a_saved_filter(samples, scheme):
    st = samples
    opts = st.client.get("/filters")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_portfolio(page, st.url)
            settled(page)
            open_it(page)
            assert_inside(page, view, False)  # no saved filter yet
            page.keyboard.press("Escape")
            gone(page)
            both = [o["account_key"] for o in opts[:2]]
            st.client.post(
                "/saved-filters",
                {"name": "Pair", "accounts": both, "account_types": [], "institutions": []},
            )
            page.reload()
            page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
            settled(page)
            open_it(page)
            pick_saved(page, "Pair", 2)
            dialog(page).get_by_label("Save this selection as").fill("A name that is typed")
            dialog(page).get_by_label("Save this selection as").press("Enter")
            dialog(page).get_by_text("Yes, delete Pair").click()
            settled(page)
            assert_inside(page, view, True)
            no_error_block(page)
            st.client.delete_saved_filter("Pair")
            page.close()
        b.close()


def test_a_filter_whose_last_account_is_closed_is_not_offered(samples):
    st = samples
    opts = st.client.get("/filters")
    a, c = opts[0]["account_key"], opts[1]["account_key"]
    st.client.post("/saved-filters", {"name": "Dead", "accounts": [a]})
    st.client.post(f"/accounts/{a}/close", {})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_portfolio(page, st.url)
        settled(page)
        open_it(page)
        assert dialog(page).get_by_label("Saved filter", exact=True).count() == 0
        page.keyboard.press("Escape")
        gone(page)
        st.client.post("/saved-filters", {"name": "Live", "accounts": [c]})
        page.reload()
        page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
        settled(page)
        open_it(page)
        dialog(page).get_by_label("Saved filter", exact=True).click()
        page.get_by_role("option").first.wait_for(state="attached", timeout=10000)
        offered = [t.strip() for t in page.get_by_role("option").all_inner_texts()]
        assert offered == ["(none)", "Live"]
        b.close()
