"""Browser tests for the five views (task 3.33): the menu, Setup alone, the two buttons under
"What changed", the returning user, the contact change in App settings, and a run that goes on
while the user visits another view. Placeholder contacts only."""

import time
from pathlib import Path

import pytest

from browser_helpers import open_last_import, stack
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
MENU = ("Import", "Portfolio", "App settings", "Account settings")
OLD, NEW = "Old Person old@example.invalid", "New Person new@example.invalid"


def new_page(p):
    b = p.chromium.launch(executable_path=SHELLS[-1])
    return b, b.new_page(viewport={"width": 1400, "height": 1400})


def link(page, name):
    return page.get_by_role("link", name=name, exact=True)


def run_and_wait(page):
    page.get_by_role("button", name="Start importing", exact=True).click()
    open_last_import(page)


def total(st) -> int:
    rows = st.client.get("/exposures")
    return sum(r[rows["columns"].index("value_cents")] for r in rows["rows"])


def leading_button(st) -> str:
    """The button the Import status panel highlights, from the engine's own answers: Set account
    types while an account has no type, else Classify holdings while anything is Unclassified,
    else Go to Portfolio."""
    if any(not a["account_type"] for a in st.client.get("/review/accounts")):
        return "Set account types"
    if sum(r["value_cents"] for r in st.client.get("/coverage/unclassified")):
        return "Classify holdings"
    return "Go to Portfolio"


def check_primary(page, st) -> None:
    lead = leading_button(st)
    for name in ("Set account types", "Classify holdings", "Go to Portfolio"):
        btn = page.get_by_role("button", name=name)
        if name == lead:
            assert "primary" in btn.get_attribute("data-testid"), name
        elif btn.count():
            assert "primary" not in btn.get_attribute("data-testid"), name


def test_menu_buttons_returning_user_and_a_run_that_survives_a_visit(tmp_path):
    with stack(tmp_path / "data", delay=0.2) as st:
        st.drop(FID, WFR)
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
            assert link(page, "Portfolio").count() == 0  # no data yet: no Portfolio entry
            for name in ("Import", "App settings", "Account settings"):
                assert link(page, name).count() == 1
            page.get_by_role("button", name="Start importing", exact=True).click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 2",
                timeout=40000,
            )
            link(page, "App settings").click()  # leave during the run
            page.get_by_text("OpenFIGI key (optional)").wait_for(timeout=20000)
            assert st.client.get("/sync")["status"] == "running"  # it did not stop
            link(page, "Import").click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 1",
                timeout=40000,
            )  # coming back shows it
            open_last_import(page)
            done = st.client.get("/sync")
            assert done["status"] == "done"
            # the status panel: accounts have no type, so "Set account types" leads
            set_types = page.get_by_role("button", name="Set account types")
            view = page.get_by_role("button", name="Go to Portfolio")
            set_types.wait_for(timeout=30000)
            assert "primary" in set_types.get_attribute("data-testid")
            assert "primary" not in view.get_attribute("data-testid")
            accounts = st.client.get("/review/accounts")
            assert accounts and all(not a["account_type"] for a in accounts)
            set_types.click()
            page.get_by_role("button", name="Close account").first.wait_for(
                timeout=20000
            )  # was: Save account
            b.close()
        before = total(st)
        for a in st.client.get("/review/accounts"):  # type every account (through the engine)
            st.client.post(f"/accounts/{a['account_key']}/type", {"account_type": "taxable"})
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)  # a returning user: opens on Import with the status panel
            view = page.get_by_role("button", name="Go to Portfolio")
            view.wait_for(timeout=40000)
            assert page.get_by_role("button", name="Set account types").count() == 0
            assert page.get_by_text("What changed").count() == 0
            check_primary(page, st)  # every account is typed: the lead comes from the data
            for name in MENU:  # the menu reaches every view
                assert link(page, name).count() == 1
            view.click()
            page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
            assert total(st) == before  # the same total as before
            for name in ("App settings", "Account settings", "Import"):
                link(page, name).click()
                page.get_by_role("heading").first.wait_for(timeout=20000)
            b.close()


def test_a_second_run_with_a_new_untyped_account_makes_set_account_types_primary(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        assert st.client.post("/sync")["started"]
        end = time.monotonic() + 90
        while st.client.get("/sync")["status"] == "running" and time.monotonic() < end:
            time.sleep(0.2)
        for a in st.client.get("/review/accounts"):
            st.client.post(f"/accounts/{a['account_key']}/type", {"account_type": "IRA"})
        st.drop(FID)
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
            run_and_wait(page)
            page.get_by_role("button", name="Go to Portfolio").wait_for(timeout=30000)
            check_primary(page, st)  # the new Fidelity account has no type, so that leads
            assert leading_button(st) == "Set account types"
            b.close()


def test_the_contact_is_changed_from_app_settings_and_the_old_one_is_never_shown(tmp_path):
    with stack(tmp_path / "data", contact=False) as st:
        st.client.post("/settings/contact", {"contact": OLD})
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            link(page, "App settings").click(timeout=40000)
            page.get_by_text("SEC contact", exact=True).wait_for(timeout=20000)
            assert "old@example" not in page.inner_text("body")  # the saved value is not shown
            page.get_by_label("Name", exact=True).fill("New Person")
            page.get_by_label("Email", exact=True).fill("new@example.invalid")
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("Contact saved").wait_for(timeout=20000)
            body = page.inner_text("body")
            assert "old@example" not in body and "new@example" not in body
            assert page.get_by_label("Email", exact=True).input_value() == ""
            b.close()
        cfg = (tmp_path / "data" / "config" / "config.yaml").read_text()
        assert "new@example.invalid" in cfg and "old@example.invalid" not in cfg


def test_the_menu_is_not_on_setup(tmp_path):
    with stack(tmp_path / "data", contact=False) as st:
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_text("a contact for the SEC").wait_for(timeout=40000)
            for name in MENU:
                assert link(page, name).count() == 0
            b.close()


def test_purge_button_is_disabled_until_PURGE_is_typed_then_it_empties_the_portfolio(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        assert st.client.post("/sync")["started"]
        end = time.monotonic() + 90
        while st.client.get("/sync")["status"] == "running" and time.monotonic() < end:
            time.sleep(0.2)
        assert st.client.state()["counts"]["current_snapshots"] == 1
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            link(page, "App settings").click(timeout=40000)
            go = page.get_by_role("button", name="Purge my data")
            go.wait_for(timeout=20000)
            assert go.is_disabled()
            assert "statements/processed" in page.inner_text("body")
            box = page.get_by_label("Type PURGE to confirm")
            box.fill("purge")  # not the word
            box.press("Enter")
            assert go.is_disabled()
            box.fill("PURGE")
            box.press("Enter")
            for _ in range(40):  # the page reruns on Enter; wait for the button to follow
                if go.is_enabled():
                    break
                time.sleep(0.25)
            assert go.is_enabled()
            assert not page.get_by_label("Also delete my classifications").is_checked()
            go.click()
            page.get_by_text("Your data was purged").wait_for(timeout=30000)
            assert link(page, "Portfolio").count() == 0  # no data: gone from the menu
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=20000)
            b.close()
        state = st.client.state()
        assert state["counts"]["current_snapshots"] == 0 and state["contact_set"] is True
