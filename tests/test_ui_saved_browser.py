"""Browser tests for task 3.38 (d) and (f): the saved classifications under the Classify form,
and named filters on the Portfolio sidebar. Real engine and web app as separate processes.
Expected numbers come from the engine's own answers."""

import re
import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import (
    click_grid_row,
    grid_index,
    no_error_block,
    open_portfolio,
    press_ok,
)
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_clicks_browser import VIEW
from test_ui_fixes_browser import (
    fill_proxy,
    modal_button,
    open_classify,
    open_holding,
    proxy_box,
)

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

samples = fx.samples
NAME = "VANG 500 INDEX TRUST"


def click_saved_row(page, row: int = 0) -> float:
    """Click the left part of a row of the Saved classifications grid (see `click_grid_row`)."""
    return click_grid_row(page, "Holding", row)


def save_voo(page, st) -> None:
    open_holding(page, st, NAME)
    fill_proxy(page, "VOO")
    modal_button(page, "Save").click()
    page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.", exact=True).wait_for(
        timeout=40000
    )
    press_ok(page)


def test_a_saved_classification_shows_under_the_table_opens_on_a_click_and_is_removed(samples):
    # was: "...shows under the form, loads on a click...": the form and its tick box are gone
    # (3.41); a click opens the entry in the modal, whose Remove button is the confirmation.
    st = samples
    value = next(
        u["value_cents"] for u in st.client.get("/unclassified") if u["description"] == NAME
    )
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        assert page.get_by_text("Nothing is saved yet").count() == 1
        save_voo(page, st)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        (entry,) = st.client.get("/classifications")
        assert (entry["description"], entry["value_cents"], entry["proxy"]) == (NAME, value, "VOO")
        page.wait_for_function(
            "() => [...document.querySelectorAll('[data-testid=stDataFrame] canvas')]"
            ".some(c => c.querySelector('th') && c.querySelector('th').textContent === 'Holding')",
            timeout=20000,
        )
        grid = page.locator("[data-testid='stDataFrame']:visible canvas").nth(
            grid_index(page, "Holding")
        )
        text = grid.evaluate("e => e.textContent")
        assert (
            NAME in text
            and "as VOO" in text
            and "confirmed" in text
            and fr.fmt_money(value) in text
        )
        assert page.locator("[role=dialog]").count() == 0  # nothing open, no form on the page
        assert page.get_by_role("button", name="Remove").count() == 0
        # a click on the row opens its entry in the modal, with Remove beside Save and Cancel
        click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        assert proxy_box(page).input_value() == "VOO"
        assert modal_button(page, "Remove").is_enabled()  # no tick box
        assert modal_button(page, "Save").count() == 1 and modal_button(page, "Cancel").count() == 1
        assert page.get_by_text("Yes, remove the saved classification").count() == 0
        # change it: the same entry is replaced, not added
        fill_proxy(page, "VTI")
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.", exact=True).wait_for(
            timeout=40000
        )
        press_ok(page)
        (entry,) = st.client.get("/classifications")
        assert entry["proxy"] == "VTI"
        # open it again and remove it
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        click_saved_row(page)
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        modal_button(page, "Remove").click()
        page.get_by_role("dialog").get_by_text(
            f"Removed the saved classification for {NAME}."
        ).wait_for(timeout=40000)
        press_ok(page)
        b.close()
    assert st.client.get("/classifications") == []
    again = next(u for u in st.client.get("/unclassified") if u["description"] == NAME)
    assert again["value_cents"] == value  # Unclassified again, the same dollars


def test_the_classify_tab_lists_saved_entries_when_nothing_is_unclassified(samples):
    st = samples
    for u in st.client.get("/unclassified"):  # classify everything by its own match
        body = (
            {"symbol": u["symbol"]}
            if u["symbol"]
            else ({"cusip": u["cusip"]} if u["cusip"] else {"description": u["description"]})
        )
        assert st.client.post("/classify", {**body, "proxy": "VOO"})
    assert st.client.get("/unclassified") == []
    entries = st.client.get("/classifications")
    assert entries
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_text("Nothing is Unclassified.").wait_for(timeout=40000)
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        grid = page.locator("[data-testid='stDataFrame']:visible canvas").nth(
            grid_index(page, "Holding")
        )
        assert grid.evaluate("e => e.querySelectorAll('tbody tr').length") >= min(len(entries), 5)
        b.close()


def cents(answer: dict) -> int:
    """The dollars in an `/exposures` answer. The answer is read once by the caller: it has
    tens of thousands of rows, and a call per row would never finish."""
    i = answer["columns"].index("value_cents")
    return sum(r[i] for r in answer["rows"])


def test_a_saved_filter_is_saved_by_key_reloaded_chosen_and_matches_the_engine(samples):
    st = samples
    st.client.delete("/saved-filters/Pair") if st.client.get("/saved-filters") else None
    opts = st.client.get("/filters")
    keys = [o["account_key"] for o in opts]
    a, b_ = keys[0], keys[1]
    kind = opts[0]["account_type"]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        page.set_default_timeout(30000)
        open_portfolio(page, st.url)
        page.get_by_label("Account", exact=True).first.click()
        for o in (opts[0], opts[1]):
            page.get_by_role("option", name=o["label"]).click()
        page.keyboard.press("Escape")
        page.get_by_text(re.compile("Value here")).first.wait_for(timeout=30000)
        want = fr.fmt_money(cents(st.client.get("/exposures", account=[a, b_])))
        page.get_by_label("Save current filters as").fill("Pair")
        page.get_by_label("Save current filters as").press("Enter")
        page.get_by_role("button", name="Save filters").click()
        for _ in range(60):  # the save is a request to the engine: wait for it to land
            if st.client.get("/saved-filters"):
                break
            time.sleep(0.25)
        (saved,) = st.client.get("/saved-filters")
        assert saved == {
            "name": "Pair",
            "accounts": [a, b_],
            "account_types": [],
            "institutions": [],
        }
        b.close()
        # a fresh page: choose the saved filter, and the total is the engine's for those filters
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        page.get_by_text("Saved filters", exact=True).wait_for(timeout=30000)
        box = page.get_by_label("Saved filters")
        box.click()
        page.get_by_role("option", name="Pair").click()
        page.get_by_role("button", name="Apply").click()
        page.get_by_text("Value here").first.wait_for(timeout=40000)
        page.wait_for_function(
            "w => [...document.querySelectorAll('[data-testid=stMetricValue]')]"
            ".some(e => e.textContent.trim() === w)",
            arg=want,
            timeout=40000,
        )  # the Value here metric is the engine's total for those two accounts
        everything = fr.fmt_money(cents(st.client.get("/exposures")))
        assert want != everything  # the filter really narrowed the portfolio
        b.close()
    assert kind  # (the account type filter is exercised by the engine tests)


# --- task 3.38b: saving a second filter, deleting from the page, names with ? # % & and spaces --
ODD = ["50% bonds?", "a#b", "ira & roth", "x y"]


def box(page):
    return page.get_by_label("Saved filters", exact=True)


def shown(page) -> str:
    """What the "Saved filters" list shows as chosen."""
    return box(page).input_value()


def sidebar_names(page) -> list[str]:
    """The names in the "Saved filters" list as the page offers them (without "(none)")."""
    box(page).click()
    page.get_by_role("option").first.wait_for(state="attached", timeout=10000)
    names = [t.strip() for t in page.get_by_role("option").all_inner_texts()]
    page.keyboard.press("Escape")
    return [n for n in names if n != "(none)"]


def engine_names(st) -> list[str]:
    return sorted(f["name"] for f in st.client.get("/saved-filters"))


def settle(page) -> None:
    time.sleep(1.5)  # the page redraws after the engine answers; give the error time to show


def save_from_page(page, st, name: str) -> None:
    before = engine_names(st)
    field = page.get_by_label("Save current filters as")
    field.fill(name)
    field.press("Enter")
    page.get_by_role("button", name="Save filters").click()
    for _ in range(60):
        if name in engine_names(st):
            break
        time.sleep(0.25)
    assert engine_names(st) == sorted({*before, name})
    settle(page)
    no_error_block(page)
    page.get_by_text("Saved filters", exact=True).wait_for(timeout=30000)
    assert shown(page) == name  # the list shows the filter just saved


def delete_from_page(page, st, name: str) -> None:
    before = engine_names(st)
    box(page).click()
    page.get_by_role("option", name=name, exact=True).click()
    page.get_by_text(f"Yes, delete {name}").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    for _ in range(60):
        if name not in engine_names(st):
            break
        time.sleep(0.25)
    assert engine_names(st) == sorted(set(before) - {name})
    settle(page)
    no_error_block(page)
    if engine_names(st):
        assert shown(page) == "(none)"  # after a delete the list shows (none)
    assert not page.get_by_text("There is no saved filter with that name").count()


def one_account(page, st) -> None:
    opt = st.client.get("/filters")[0]
    page.get_by_label("Account", exact=True).first.click()
    page.get_by_role("option", name=opt["label"]).click()
    page.keyboard.press("Escape")
    page.get_by_text(re.compile("Value here")).first.wait_for(timeout=30000)


def test_saving_three_filters_one_after_another_and_deleting_them_from_the_page(samples):
    st = samples
    names = ["First", "Second", "Third"]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        page.set_default_timeout(30000)
        open_portfolio(page, st.url)
        one_account(page, st)
        for i, n in enumerate(names):  # the second and third save find a list already drawn
            save_from_page(page, st, n)
            assert engine_names(st) == sorted(names[: i + 1])
            assert set(sidebar_names(page)) == set(names[: i + 1])
        for i, n in enumerate(names):
            delete_from_page(page, st, n)
            assert engine_names(st) == sorted(names[i + 1 :])
        assert engine_names(st) == []
        no_error_block(page)
        page.get_by_label("Save current filters as").wait_for()  # only this is left
        assert page.get_by_text("Saved filters", exact=True).count() == 0
        b.close()
    assert st.client.get("/saved-filters") == []


def test_filters_named_with_odd_characters_are_deleted_from_the_page(samples):
    st = samples
    for n in ODD:
        st.client.post("/saved-filters", {"name": n, "accounts": [], "account_types": [],
                                          "institutions": ["fidelity"]})  # fmt: skip
    assert engine_names(st) == sorted(ODD)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        page.set_default_timeout(30000)
        open_portfolio(page, st.url)
        page.get_by_text("Saved filters", exact=True).wait_for(timeout=30000)
        assert set(sidebar_names(page)) == set(ODD)
        left = list(ODD)
        for n in ODD:
            delete_from_page(page, st, n)
            left.remove(n)
            assert engine_names(st) == sorted(left)
        b.close()
    assert st.client.get("/saved-filters") == []
