"""Browser tests for task 3.42: Account settings is one row per account with a friendly name, a
type dropdown and Close account, and nothing has a Save button. Real engine and web app as
separate processes on the four samples; the web app talks to the engine through a counting proxy,
so the calls it makes are counted here. Expected values come from the engine's own answers."""

import time

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import no_error_block, open_portfolio, press_ok, stack
from portfolio_xray.bundle import DEFAULT_PATH
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

VIEW = {"width": 1280, "height": 720}


@pytest.fixture
def counted(tmp_path_factory):
    data = tmp_path_factory.mktemp("accounts") / "data"
    with stack(data, env={"PORTFOLIO_BUNDLE": str(DEFAULT_PATH)}, count_calls=True) as st:
        st.drop(*fx.SAMPLES)
        st.client.post("/sync")
        assert fx.wait_run(st)["status"] == "done"
        yield st


def open_accounts(page, st) -> None:
    page.goto(st.url)
    page.get_by_role("link", name="Account settings").click(timeout=40000)
    page.get_by_role("button", name="Close account").first.wait_for(timeout=30000)
    no_error_block(page)


def row_of(page, a: dict):
    return page.locator(f".st-key-acct_row_{a['account_key'][:12]}")


def writes(st, since: int, path: str | None = None) -> int:
    """Calls other than GET the web app sent after the first `since` calls (to `path` if given)."""
    return sum(1 for m, p in st.calls[since:] if m != "GET" and (path is None or p == path))


def settle(seconds: float = 1.0) -> None:
    time.sleep(seconds)


# What each row shows as "Saved", sampled on every frame from the first key press or click.
SAVED_JS = """() => {
  window.__sv = {down: null, rows: {}};
  const mark = () => { if (window.__sv.down === null) window.__sv.down = performance.now(); };
  document.addEventListener('keydown', mark, true);
  document.addEventListener('pointerdown', mark, true);
  const tick = () => {
    if (window.__sv.down !== null) {
      const t = performance.now() - window.__sv.down;
      document.querySelectorAll('[class*=st-key-acct_row_]').forEach(r => {
        const k = [...r.classList].find(c => c.startsWith('st-key-acct_row_'));
        const e = r.querySelector('.acct-saved');
        const cs = e && getComputedStyle(e);
        const shown = !!e && cs.visibility !== 'hidden' && parseFloat(cs.opacity) > 0.02;
        const o = window.__sv.rows[k] = window.__sv.rows[k] || {first: null, last: null};
        if (shown) { if (o.first === null) o.first = t; o.last = t; }
      });
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}"""


def watch_saved(page) -> None:
    page.evaluate(SAVED_JS)


def check_saved(page, a: dict, what: str) -> None:
    """ "Saved" showed in this row within 500 ms of the press, in no other row, and was gone by
    4 s (it is looked at only after waiting that long)."""
    want = f"st-key-acct_row_{a['account_key'][:12]}"
    time.sleep(4.2)
    rows = page.evaluate("() => window.__sv.rows")
    seen = {k: (v["first"], v["last"]) for k, v in rows.items() if v["first"] is not None}
    print(f"SAVED {what}: {seen}")
    assert list(seen) == [want], f"{what}: Saved was shown in {list(seen)}, not only in {want}"
    first, last = seen[want]
    assert first < 500, f"{what}: Saved came {first:.0f} ms after the press"
    assert last < 4000, f"{what}: Saved was still shown {last:.0f} ms after the press"
    assert row_of(page, a).locator(".acct-saved").count() <= 1
    no_error_block(page)


def accounts(st) -> list[dict]:
    return st.client.get("/review/accounts")


def test_one_row_per_open_account_each_on_one_line_with_no_save_button(counted):
    st = counted
    accts = accounts(st)
    assert len(accts) >= 3
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        assert page.get_by_role("button", name="Save account").count() == 0
        assert page.get_by_role("button", name="Mark as closed").count() == 0
        assert page.get_by_text("Yes, mark").count() == 0  # the tick box is gone
        assert page.locator("[class*=st-key-acct_row_]").count() == len(accts)  # one row each
        assert page.get_by_role("button", name="Close account").count() == len(accts)
        for head in ("Name", "Holdings as of", "Imported"):
            assert page.get_by_text(head, exact=True).count() >= 1
        for a in accts:
            r = row_of(page, a)
            assert a["label"] in r.inner_text()
            assert (a["statement_date"] or "") in r.inner_text()
            parts = r.evaluate(
                """e => { const box = x => { const r = x.getBoundingClientRect();
                    return [r.left, r.right, (r.top + r.bottom) / 2]; };
                  const q = s => e.querySelector(s);
                  return [box(q('[data-testid=stMarkdownContainer]')),
                    box(q('input[aria-label="Friendly name"]')), box(q('input[role=combobox]')),
                    box(q('button')), innerWidth]; }"""
            )
            *boxes, width = parts
            centres = [bx[2] for bx in boxes]
            assert max(centres) - min(centres) < 20, f"the row is not on one line: {parts}"
            lefts = [bx[0] for bx in boxes]
            assert lefts == sorted(lefts) and boxes[-1][1] <= width, parts
        sideways = page.evaluate(
            "() => { const m = document.querySelector('[data-testid=stMain]');"
            " return m.scrollWidth - m.clientWidth; }"
        )
        assert sideways <= 1, f"sideways scroll of {sideways}px"
        b.close()


def test_a_friendly_name_saves_on_enter_and_on_leaving_the_box_once_each(counted):
    st = counted
    a, other = accounts(st)[0], accounts(st)[1]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        box = row_of(page, a).locator("input[aria-label='Friendly name']")
        # Enter: exactly one POST .../name, Saved in this row only, gone in 4 s
        calls = len(st.calls)
        watch_saved(page)
        box.fill("Kid savings")
        box.press("Enter")
        page.get_by_text("Saved", exact=True).first.wait_for(timeout=5000)
        check_saved(page, a, "enter")
        assert writes(st, calls) == 1
        assert writes(st, calls, f"/accounts/{a['account_key']}/name") == 1
        (now,) = [x for x in accounts(st) if x["account_key"] == a["account_key"]]
        assert (now["friendly_name"], now["label"]) == ("Kid savings", a["label"])
        assert a["label"] in row_of(page, a).inner_text()  # the Name column keeps the label
        # leaving the box by a click elsewhere saves too
        calls = len(st.calls)
        watch_saved(page)
        other_box = row_of(page, other).locator("input[aria-label='Friendly name']")
        other_box.fill("Joint")
        page.get_by_text("Accounts", exact=True).first.click()  # a click elsewhere
        page.get_by_text("Saved", exact=True).first.wait_for(timeout=5000)
        check_saved(page, other, "leave")
        assert writes(st, calls) == 1
        assert writes(st, calls, f"/accounts/{other['account_key']}/name") == 1
        # leaving a box unchanged sends nothing
        calls = len(st.calls)
        box = row_of(page, a).locator("input[aria-label='Friendly name']")
        box.click()
        page.get_by_text("Accounts", exact=True).first.click()
        settle(1.5)
        assert writes(st, calls) == 0, "an unchanged box sent a call"
        box.click()
        box.press("Enter")
        settle(1.5)
        assert writes(st, calls) == 0, "Enter on an unchanged box sent a call"
        # an empty name clears it
        calls = len(st.calls)
        box.fill("")
        box.press("Enter")
        settle(1.5)
        assert writes(st, calls) == 1
        (now,) = [x for x in accounts(st) if x["account_key"] == a["account_key"]]
        assert now["friendly_name"] is None and now["label"] == a["label"]
        no_error_block(page)
        b.close()


def pick_type(page, a: dict, name: str) -> None:
    row_of(page, a).get_by_role("combobox").click()
    page.get_by_role("option", name=name, exact=True).click()


def test_picking_a_type_saves_once_shows_saved_and_survives_a_reload(counted):
    st = counted
    a = next(x for x in accounts(st) if not x["account_type"])
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        row_of(page, a).get_by_role("combobox").wait_for(timeout=20000)
        assert "Not set" in row_of(page, a).inner_html()  # an account with no type
        calls = len(st.calls)
        watch_saved(page)
        pick_type(page, a, "Roth")
        page.get_by_text("Saved", exact=True).first.wait_for(timeout=5000)
        check_saved(page, a, "type")
        assert writes(st, calls) == 1
        assert writes(st, calls, f"/accounts/{a['account_key']}/type") == 1
        page.reload()
        page.get_by_role("button", name="Close account").first.wait_for(timeout=30000)
        assert row_of(page, a).get_by_role("combobox").input_value() == "Roth"
        (now,) = [x for x in accounts(st) if x["account_key"] == a["account_key"]]
        assert now["account_type"] == "Roth"
        # a type once set cannot be set back to none: the dropdown has no "Not set" entry
        row_of(page, a).get_by_role("combobox").press("ArrowDown")  # opens the list
        page.get_by_role("option").first.wait_for(timeout=10000)
        settle(0.5)
        names = page.evaluate(
            "() => [...document.querySelectorAll('[role=option]')].map(o => o.textContent.trim())"
        )
        assert names == ["taxable", "IRA", "Roth", "401k", "HSA"], names
        page.keyboard.press("Escape")
        b.close()


def test_a_refused_save_says_not_saved_in_its_row_and_the_widget_shows_the_stored_value(counted):
    st = counted
    a, other = accounts(st)[0], accounts(st)[1]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        stored = a["friendly_name"] or ""
        st.refuse[f"/accounts/{a['account_key']}/name"] = "The database is locked."
        box = row_of(page, a).locator("input[aria-label='Friendly name']")
        box.fill("Will not stick")
        box.press("Enter")
        row_of(page, a).get_by_text("Not saved: The database is locked.").wait_for(timeout=10000)
        settle(5.0)  # it stays
        assert row_of(page, a).get_by_text("Not saved: The database is locked.").count() == 1
        assert row_of(page, other).get_by_text("Not saved").count() == 0
        assert row_of(page, a).locator(".acct-saved").count() == 0
        assert row_of(page, a).locator("input[aria-label='Friendly name']").input_value() == stored
        # the type, refused too
        a2 = next(x for x in accounts(st) if not x["account_type"])
        st.refuse[f"/accounts/{a2['account_key']}/type"] = "The database is locked."
        pick_type(page, a2, "IRA")
        row_of(page, a2).get_by_text("Not saved: The database is locked.").wait_for(timeout=10000)
        assert "Not set" in row_of(page, a2).inner_html()  # the stored value (none) is shown
        (now,) = [x for x in accounts(st) if x["account_key"] == a2["account_key"]]
        assert now["account_type"] is None
        no_error_block(page)
        b.close()


def test_close_account_asks_in_a_modal_cancel_sends_nothing_and_ok_closes_it_once(counted):
    st = counted
    victim = accounts(st)[0]
    exp = st.client.get("/exposures", account=victim["account_key"])
    value = sum(r[exp["columns"].index("value_cents")] for r in exp["rows"])
    whole = st.client.get("/exposures")
    before = sum(r[whole["columns"].index("value_cents")] for r in whole["rows"])
    assert value > 0
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        # Cancel: no call, the row stays
        calls = len(st.calls)
        row_of(page, victim).get_by_role("button", name="Close account").click()
        dialog = page.get_by_role("dialog")
        dialog.wait_for(timeout=10000)
        assert fr.clean_text(victim["label"]) in dialog.inner_text()  # titled with the account
        assert "A closed account leaves your totals. Its history is kept." in dialog.inner_text()
        inside = dialog.evaluate(
            "e => { const r = e.getBoundingClientRect(); return r.top >= 0 && "
            "r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth; }"
        )
        assert inside, "the modal is not inside the window"
        page.keyboard.press("Escape")  # not dismissible
        page.mouse.click(4, 4)
        settle(0.6)
        assert page.locator("[role=dialog]").count() == 1
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=10000)
        assert writes(st, calls) == 0
        assert row_of(page, victim).count() == 1
        # OK: exactly one POST .../close, the modal and the row go
        row_of(page, victim).get_by_role("button", name="Close account").click()
        dialog.wait_for(timeout=10000)
        dialog.get_by_role("button", name="OK", exact=True).click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=10000)
        row_of(page, victim).wait_for(state="detached", timeout=10000)
        settle(1.5)
        assert writes(st, calls) == 1
        assert writes(st, calls, f"/accounts/{victim['account_key']}/close") == 1
        no_error_block(page)
        assert victim["account_key"] not in [x["account_key"] for x in accounts(st)]
        # the total on Portfolio drops by exactly that account's dollars
        page.get_by_role("link", name="Portfolio").click()
        page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
        now = st.client.get("/exposures")
        after = sum(r[now["columns"].index("value_cents")] for r in now["rows"])
        assert after == before - value
        page.wait_for_function(
            "t => document.body.innerText.includes(t)", arg=fr.fmt_money(after), timeout=30000
        )
        b.close()


def test_a_refused_close_shows_the_sentence_in_the_modal_and_ok_closes_only_the_modal(counted):
    st = counted
    victim = accounts(st)[0]
    st.refuse[f"/accounts/{victim['account_key']}/close"] = "The database is locked."
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        calls = len(st.calls)
        row_of(page, victim).get_by_role("button", name="Close account").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="OK", exact=True).click()
        dialog.get_by_text("Not closed: The database is locked.").wait_for(timeout=10000)
        settle(0.8)
        assert writes(st, calls) == 1
        press_ok(page)
        assert row_of(page, victim).count() == 1  # the account is still open
        assert writes(st, calls) == 1
        b.close()


def test_the_portfolio_filter_and_coverage_show_the_friendly_name_else_the_label(counted):
    st = counted
    a = accounts(st)[0]
    st.client.post(f"/accounts/{a['account_key']}/name", {"name": "Kid savings"})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_portfolio(page, st.url)
        from test_ui_filter_modal_browser import open_it

        open_it(page)
        page.get_by_role("dialog").get_by_label("Account", exact=True).click()
        page.get_by_role("option").first.wait_for(timeout=10000)
        names = [o.inner_text().strip() for o in page.get_by_role("option").all()]
        assert "Kid savings" in names and a["label"] not in names
        # the list scrolls, so the rest is checked against what the engine gives the page
        want = [f["label"] for f in st.client.get("/filters")]
        assert "Kid savings" in want and a["label"] not in want
        assert [n for n in names if n != "Select all"] == want[: len(names) - 1]
        page.keyboard.press("Escape")
        coverage = [r["account"] for r in st.client.get("/coverage/accounts")]
        assert "Kid savings" in coverage and a["label"] not in coverage
        no_error_block(page)
        b.close()


def names_top_to_bottom(page) -> list[str]:
    """The Name column (the fixed label) of every row, in the order drawn."""
    return page.evaluate(
        "() => [...document.querySelectorAll('[class*=st-key-acct_row_]')]"
        ".map(r => r.querySelector('[data-testid=stMarkdownContainer]').textContent.trim())"
    )


def row_top(page, a: dict) -> float:
    return row_of(page, a).evaluate("e => e.getBoundingClientRect().top")


def test_rows_do_not_move_when_a_type_is_picked_or_a_row_is_renamed(counted):
    st = counted
    accts = accounts(st)
    labels = [a["label"] for a in accts]
    assert labels == sorted(labels)  # the engine's order: by the fixed label
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_accounts(page, st)
        before = names_top_to_bottom(page)
        assert before == labels
        third, first, second = accts[2], accts[0], accts[1]
        tops = {a["account_key"]: row_top(page, a) for a in (third, first, second)}
        # a type in the third row: it stays third, at the same y, with its Saved in the window
        third_row = row_of(page, third)
        third_row.scroll_into_view_if_needed()
        tops[third["account_key"]] = row_top(page, third)
        pick_type(page, third, "Roth")
        saved = third_row.locator(".acct-saved")
        saved.wait_for(timeout=5000)
        inside = saved.evaluate(
            "e => { const r = e.getBoundingClientRect();"
            " return r.top >= 0 && r.bottom <= innerHeight; }"
        )
        assert inside, "Saved is outside the window"
        assert abs(row_top(page, third) - tops[third["account_key"]]) <= 2
        assert names_top_to_bottom(page) == before
        settle(1.0)
        # rename the first row "Zzz" and the second "Aaa": nothing moves
        page.evaluate("() => document.querySelector('[data-testid=stMain]').scrollTo(0, 0)")
        settle(0.5)
        tops = {a["account_key"]: row_top(page, a) for a in (first, second)}
        for a, name in ((first, "Zzz"), (second, "Aaa")):
            box = row_of(page, a).locator("input[aria-label='Friendly name']")
            box.fill(name)
            box.press("Enter")
            row_of(page, a).locator(".acct-saved").wait_for(timeout=5000)
            assert names_top_to_bottom(page) == before, f"rows moved after renaming to {name}"
            assert abs(row_top(page, a) - tops[a["account_key"]]) <= 2
            settle(0.5)
        settle(1.0)
        assert names_top_to_bottom(page) == before
        assert [a["label"] for a in accounts(st)] == labels  # the engine's order is the same
        no_error_block(page)
        b.close()
