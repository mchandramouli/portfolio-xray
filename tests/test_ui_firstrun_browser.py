"""Browser test for first run and review items (tasks 3.9 and 3.21): nothing here uses the
command line. A real engine and web app on an empty data folder: set the SEC contact, process
a statement, set the account type, confirm a held snapshot, name a file with no account number.
The engine refuses every outbound request (`PORTFOLIO_HTTP_OFFLINE`), so a saved contact still
reaches no network.
"""

import re
import time
from pathlib import Path

import pytest

from browser_helpers import open_last_import, stack
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

B = Path(__file__).parent / "fixtures/brokers"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
NONUM = B / "generic/no_account_number.csv"
FAKE_CONTACT = "Test Person person@example.invalid"


def press_and_wait(page):
    page.get_by_role("button", name="Start importing", exact=True).click()
    open_last_import(page, timeout=90000)
    time.sleep(3)  # the end of a run refreshes the whole page once; let it finish


def truncated(src):
    lines = src.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    return "\n".join(lines[: len(lines) // 4])


def test_first_run_to_a_confirmed_held_snapshot_without_the_command_line(tmp_path):
    data = tmp_path / "data"  # nothing exists yet
    with stack(data, contact=False) as st:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1600})
            page.goto(st.url)
            # first run: the setup panel explains why and where
            page.get_by_text("a contact for the SEC").wait_for(timeout=60000)
            body = page.inner_text("body")
            assert "only to sec.gov" in body and "look-through" in body
            assert st.client.state()["contact_set"] is False
            # Setup alone: the form only. No menu, no file list, no tabs, no Start importing.
            assert page.get_by_role("link", name="Import").count() == 0
            assert page.get_by_role("link", name="App settings").count() == 0
            assert page.get_by_role("button", name="Start importing").count() == 0
            assert page.get_by_role("tab").count() == 0
            name, email = FAKE_CONTACT.split(" ", 2)[:2], FAKE_CONTACT.split(" ")[-1]
            name = " ".join(name)
            page.get_by_label("Name", exact=True).fill(name)
            page.get_by_label("Email", exact=True).fill("not-an-email")  # no @: refused here
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("The email must look like").wait_for(timeout=20000)
            assert st.client.state()["contact_set"] is False  # nothing was sent to the engine
            page.get_by_label("Email", exact=True).fill("")
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("Enter both a name and an email").wait_for(timeout=20000)
            page.get_by_label("Email", exact=True).fill(email)
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("a contact for the SEC").wait_for(state="detached", timeout=20000)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=20000)
            assert st.client.state()["contact_set"] is True  # saving went to Import
            assert FAKE_CONTACT not in page.inner_text("body")  # never echoed back
            assert (data / "config" / "config.yaml").read_text().count("example.invalid") == 1

            st.drop(WFR)
            page.get_by_role("button", name="Refresh list").first.click()
            page.get_by_text("1 file waiting in the inbox").wait_for(timeout=20000)
            press_and_wait(page)

            # "Set account types" is the highlighted button and opens Account settings
            set_types = page.get_by_role("button", name="Set account types")
            set_types.wait_for(timeout=20000)
            assert "primary" in set_types.get_attribute("data-testid")
            set_types.click()
            page.get_by_role("button", name="Save account").wait_for(timeout=20000)
            for _ in range(4):  # the page may refresh once more: retry the form
                box = page.get_by_role("combobox", name=re.compile("Type")).first
                box.click()
                box.fill("taxable")
                box.press("Enter")
                page.get_by_role("button", name="Save account").click()
                saved = False
                for _ in range(10):
                    if st.client.get("/review/accounts")[0]["account_type"]:
                        saved = True
                        break
                    time.sleep(0.5)
                if saved:
                    break
            page.get_by_text("Saved.", exact=True).first.wait_for(timeout=20000)
            assert st.client.get("/review/accounts")[0]["account_type"] == "taxable"
            page.get_by_role("link", name="Import").click()

            # a truncated later statement is held; confirm it in the page
            (data / "inbox" / "later.csv").write_text(truncated(WFR))
            page.get_by_role("button", name="Refresh list").first.click()
            page.get_by_text("1 file waiting in the inbox").wait_for(timeout=20000)
            page.get_by_role("button", name="Start importing", exact=True).click()
            page.get_by_text("held for review.", exact=False).first.wait_for(timeout=90000)
            page.get_by_role("button", name="Confirm: the drop is real").wait_for(timeout=30000)
            time.sleep(3)
            assert "A statement is much smaller" in page.inner_text("body")
            page.get_by_role("button", name="Confirm: the drop is real").click()
            page.get_by_text("Confirmed.").wait_for(timeout=20000)
            b.close()
        counts = st.client.get("/review/counts")
        assert counts["held_snapshots"] == 0 and "drop_guard" not in counts["by_kind"]
        assert st.client.get("/state")["counts"]["current_snapshots"] == 1


def test_a_file_without_an_account_number_is_named_in_the_page_and_imported(tmp_path):
    data = tmp_path / "data"
    with stack(data) as st:
        st.drop(NONUM)
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1600})
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=60000)
            page.get_by_role("button", name="Start importing", exact=True).click()
            page.get_by_text("Files that need an account name").wait_for(timeout=30000)
            time.sleep(3)
            page.get_by_role("textbox", name="Account name").fill("Joint savings")
            page.get_by_role("button", name="Save name").click()
            page.get_by_text("Saved. Press Start importing").wait_for(timeout=20000)
            first_run = st.client.get("/sync")["run_id"]
            for _ in range(5):  # a click made while the page redraws is lost: press until the
                page.get_by_role("button", name="Start importing", exact=True).click()
                for _ in range(24):  # engine says a new run began
                    if st.client.get("/sync")["run_id"] != first_run:
                        break
                    time.sleep(0.25)
                else:
                    continue
                break
            assert st.client.get("/sync")["run_id"] != first_run, "no second run started"
            page.get_by_text("Files that need an account name").wait_for(
                state="detached", timeout=90000
            )
            b.close()
        end = time.monotonic() + 90
        while time.monotonic() < end:  # the second run's snapshot
            if st.client.get("/state")["counts"]["current_snapshots"]:
                break
            time.sleep(0.2)
        assert st.client.get("/state")["counts"]["current_snapshots"] == 1
        assert "Joint savings" in st.client.get("/review/accounts")[0]["label"]
