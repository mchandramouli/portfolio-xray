"""Browser tests for task 4.6: the plan's starting balance from a saved filter. A real engine and
web app as separate processes, through the counting proxy, on the four samples. Expected texts and
numbers come from the test's own calls to the engine."""

import json

import pytest
from playwright.sync_api import expect

import test_ui_projection_browser as pj
from browser_helpers import no_error_block
from portfolio_xray.projection.mix import from_totals
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_projection_browser import (
    VIEWS,
    close_modal,
    dialog,
    fill_basics,
    lines,
    open_modal,
    open_view,
    press_run,
    save,
    settled,
)

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

samples = pj.samples
NAME = "Retire $ *core*"
GONE = "The saved filter this plan uses is gone. Choose another on the plan's first line."


def usable(st) -> list[str]:
    """Accounts with stocks, bonds or cash in them (a filter of any other cannot start a run)."""
    out = []
    for o in st.client.get("/filters"):
        d = st.client.get("/exposures", account=[o["account_key"]])
        i, k = d["columns"].index("value_cents"), d["columns"].index("asset_class")
        totals: dict[str, int] = {}
        for r in d["rows"]:
            totals[r[k]] = totals.get(r[k], 0) + r[i]
        try:
            from_totals(totals)
        except Exception:  # noqa: BLE001, S112
            continue
        out.append(o["account_key"])
    assert len(out) >= 2
    return out


def make_filter(st, accounts) -> dict:
    st.client.post("/saved-filters", {"name": NAME, "accounts": accounts})
    return st.client.get("/projection/start", filter=NAME)


def line_one(page) -> str:
    return lines(page)[0]


def want_line(start: dict) -> str:
    return (
        f"Starting balance {fr.fmt_money(start['start_cents'])}. Saved filter {NAME}: "
        f"{start['accounts']} of {start['open_accounts']} open accounts, "
        "as of your latest statements."
    )


def start_calls(st, since) -> list:
    return [c for c in st.calls[since:] if c[1] == "/projection/start"]


def test_no_link_without_a_saved_filter_and_the_modal_follows_the_choice(samples):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert page.locator(".st-key-proj_c_start").count() == 0  # no saved filter: no link
        assert line_one(page) == pj.start_line(info)
        acc = usable(st)[0]
        start = make_filter(st, [acc])
        page.reload()
        page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
        settled(page)
        assert page.locator(".st-key-proj_c_start button").count() == 1
        before = len(st.calls)
        open_modal(page, "start")
        drop = dialog(page).get_by_label("Accounts included", exact=True)
        assert drop.input_value() == fr.ALL_OPEN
        assert not start_calls(st, before)  # nothing asked on opening
        for how in ("escape", "x"):  # choose, then close any other way: nothing changes
            drop.click()
            page.get_by_role("option", name=NAME, exact=True).click()
            expect(dialog(page)).to_contain_text(
                f"{start['accounts']} of {start['open_accounts']} open accounts", timeout=20000
            )
            settled(page)
            text = dialog(page).inner_text()
            assert fr.fmt_money(start["start_cents"]) in text
            assert f"{start['accounts']} of {start['open_accounts']} open accounts" in text
            assert "Saved filters are made on Portfolio" in text
            close_modal(page, how)
            assert line_one(page) == pj.start_line(info)
            open_modal(page, "start")
            drop = dialog(page).get_by_label("Accounts included", exact=True)
        assert len(start_calls(st, before)) == 2  # one per choice made, none on opening
        drop.click()
        page.get_by_role("option", name=NAME, exact=True).click()
        settled(page)
        save(page)
        assert line_one(page) == want_line(start)
        avg = info["averages"]
        answer = st.client.get("/projection/mix-return", filter=NAME)
        assert lines(page)[1].replace("\n", " ") == fr.mix_sentence(
            start["mix"], answer, {}, avg
        ).replace("**", "")
        page.get_by_text("What this projection assumes").click()
        page.get_by_text(fr.mix_line(start["mix"]), exact=False).wait_for(timeout=20000)
        no_error_block(page)
        b.close()


def test_a_run_sends_the_filter_only_when_set_and_changing_it_marks_the_inputs(samples):
    st = samples
    acc = usable(st)[0]
    make_filter(st, [acc])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        open_modal(page, "start")
        dialog(page).get_by_label("Accounts included", exact=True).click()
        page.get_by_role("option", name=NAME, exact=True).click()
        settled(page)
        save(page)
        press_run(page, st)
        (_, sent), *_ = pj.posts(st)[-1:]
        assert sent["filter"] == NAME
        own = pj.own_run(st, sent)
        assert pj.headline(page).first.inner_text() == fr.projection_headline(own, sent)
        # back to every open account: "Inputs changed", and the next run sends no filter
        open_modal(page, "start")
        dialog(page).get_by_label("Accounts included", exact=True).click()
        page.get_by_role("option", name=fr.ALL_OPEN, exact=True).click()
        settled(page)
        save(page)
        assert page.get_by_text(fr.INPUTS_CHANGED).count() == 1
        press_run(page, st)
        assert "filter" not in pj.posts(st)[-1][1]
        # a Save of the same choice does not mark them
        open_modal(page, "start")
        save(page)
        assert page.get_by_text("Inputs changed").count() == 0
        no_error_block(page)
        b.close()


def test_a_reload_shows_the_saved_plans_filter_and_a_deleted_one_is_refused_in_place(samples):
    st = samples
    acc = usable(st)[0]
    start = make_filter(st, [acc])
    body = pj.saved_plan(st, filter=NAME)
    assert body["filter"] == NAME
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert line_one(page) == want_line(start)
        press_run(page, st)
        shown = pj.headline(page).first.inner_text()
        st.client.delete_saved_filter(NAME)  # deleted elsewhere
        page.get_by_role("link", name="Portfolio", exact=True).click()
        page.get_by_text("Included:").first.wait_for(timeout=30000)
        page.get_by_role("link", name="Projection", exact=True).click()
        page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
        settled(page)
        assert line_one(page) == f"Starting balance: {GONE}"
        assert page.locator(".st-key-proj_c_start button").count() == 1  # "Change" is there
        assert page.get_by_role("button", name="Run plan").is_disabled()
        assert page.get_by_text(fr.NOT_READY).count() == 1
        assert pj.headline(page).first.inner_text() == shown  # the last result stays
        open_modal(page, "start")
        drop = dialog(page).get_by_label("Accounts included", exact=True)
        assert drop.input_value() == fr.ALL_OPEN
        save(page)
        assert page.get_by_role("button", name="Run plan").is_enabled()
        assert line_one(page) == pj.start_line(st.client.get("/projection"))
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_starting_balance_modal_is_inside_the_window_as_it_opens(samples, scheme):
    st = samples
    make_filter(st, usable(st)[:2])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_view(page, st)
            open_modal(page, "start")
            m = page.evaluate(
                """() => { const d = document.querySelector('[role=dialog]');
                const r = d.getBoundingClientRect();
                const save = [...d.querySelectorAll('button')]
                  .find(b => b.innerText.trim() === 'Save');
                const moved = [d, ...d.querySelectorAll('*')].filter(e => e.scrollTop !== 0 &&
                  /auto|scroll/.test(getComputedStyle(e).overflowY)).length;
                return {top: r.top, bottom: r.bottom, save: save.getBoundingClientRect().bottom,
                        moved, sideways: document.documentElement.scrollWidth > innerWidth}; }"""
            )
            assert 0 <= m["top"] and m["bottom"] <= view["height"], (view, m)
            assert m["save"] <= view["height"] and m["moved"] == 0 and not m["sideways"], m
            no_error_block(page)
            page.close()
        b.close()


def test_the_body_holds_no_filter_key_for_a_plan_without_one(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        assert "filter" not in pj.posts(st)[-1][1]
        assert json.dumps(pj.posts(st)[-1][1]).count("filter") == 0
        b.close()
