"""Browser test for first run and review items (task 3.9): nothing here uses the command line.

An empty data folder: set the SEC contact, process a statement, set the account type, then
confirm a held snapshot. The sync is the real one (offline: provider answers from a recording;
the contact, once saved, must still reach no network, so the helper uses a replay client).
"""

import json
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from test_ui_browser import SHELLS, playwright_sync

HELPER = serve = None  # the helpers are gone; this file is rebuilt in 3.21

pytestmark = pytest.mark.skip(
    reason="drove the sync through a child process (removed in 3.16); rebuilt on the engine in 3.21"
)

B = Path(__file__).parent / "fixtures/brokers"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
NONUM = B / "generic/no_account_number.csv"
FAKE_CONTACT = "Test Person person@example.invalid"


def db(data):
    c = sqlite3.connect(f"file:{data / 'portfolio.db'}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def env():
    cmd = [sys.executable, str(HELPER), "{data_dir}", "{run_id}", "0"]
    return {"PORTFOLIO_SYNC_COMMAND": json.dumps(cmd), "SEC_USER_AGENT": ""}


def press_and_wait(page, previous_runs):
    page.get_by_role("button", name="Start Processing", exact=True).click()
    page.wait_for_function("() => document.body.innerText.includes('What changed')", timeout=90000)


def truncated(src):
    lines = src.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    return "\n".join(lines[: len(lines) // 4])


def test_first_run_to_a_confirmed_held_snapshot_without_the_command_line(tmp_path):
    data = tmp_path / "data"  # nothing exists yet
    proc, url = serve(data, env())
    try:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1600})
            page.goto(url)
            # first run: the setup panel explains why and where, and the folders now exist
            page.get_by_text("a contact for the SEC").wait_for(timeout=60000)
            body = page.inner_text("body")
            assert (
                "only to sec.gov" in body
                and "no look-through" in body.lower()
                or "look-through" in body
            )
            assert (data / "inbox").is_dir() and (data / "portfolio.db").exists()
            page.get_by_label("Name and email").fill("x")
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("must be a name and an email").wait_for(timeout=20000)
            page.get_by_label("Name and email").fill(FAKE_CONTACT)
            page.get_by_role("button", name="Save contact").click()
            page.get_by_text("a contact for the SEC").wait_for(state="detached", timeout=20000)
            assert (data / "config" / "config.yaml").read_text().count("example.invalid") == 1

            # drop a file in the inbox and process it
            shutil.copy(WFR, data / "inbox")
            page.get_by_role("button", name="Refresh list").click()
            page.get_by_text("1 file(s) waiting in the inbox").wait_for(timeout=20000)
            press_and_wait(page, 0)

            # set the account type
            # the panel opens by itself while something needs review
            page.get_by_role("button", name="Save account").wait_for(timeout=20000)
            for _ in range(4):  # the page refreshes itself once more after a run: retry the form
                box = page.get_by_role("combobox", name=re.compile("Type")).first
                box.click()
                box.fill("taxable")
                box.press("Enter")
                page.get_by_role("button", name="Save account").click()
                saved = False
                for _ in range(10):  # the save lands a moment after the click
                    if db(data).execute("SELECT account_type FROM accounts").fetchone()[0]:
                        saved = True
                        break
                    time.sleep(0.5)
                if saved:
                    break
            page.get_by_text("Saved.", exact=True).first.wait_for(timeout=20000)
            assert db(data).execute("SELECT account_type FROM accounts").fetchone()[0] == "taxable"

            # a truncated later statement is held; confirm it in the page
            (data / "inbox" / "later.csv").write_text(truncated(WFR))
            page.get_by_role("button", name="Refresh list").click()
            page.get_by_text("1 file(s) waiting in the inbox").wait_for(timeout=20000)
            page.get_by_role("button", name="Start Processing", exact=True).click()
            page.get_by_text("Held for review").first.wait_for(timeout=90000)
            page.get_by_role("button", name="Confirm: the drop is real").wait_for(timeout=30000)
            time.sleep(3)
            assert "A statement is much smaller" in page.inner_text("body")
            page.get_by_role("button", name="Confirm: the drop is real").click()
            page.get_by_text("Confirmed.").wait_for(timeout=20000)
            b.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    c = db(data)
    assert [r[0] for r in c.execute("SELECT status FROM snapshots ORDER BY snapshot_id")] == [
        "active", "active",
    ]  # fmt: skip
    assert (
        c.execute(
            "SELECT COUNT(*) FROM review_items WHERE kind='drop_guard' AND status='open'"
        ).fetchone()[0]
        == 0
    )


def test_a_file_without_an_account_number_is_named_in_the_page_and_imported(tmp_path):
    data = tmp_path / "data"
    (data / "inbox").mkdir(parents=True)
    shutil.copy(NONUM, data / "inbox")
    proc, url = serve(data, env())
    try:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1600})
            page.goto(url)
            page.get_by_role("button", name="Start Processing", exact=True).wait_for(timeout=60000)
            page.get_by_role("button", name="Start Processing", exact=True).click()
            page.get_by_text("Held for review").first.wait_for(timeout=90000)
            page.get_by_text("Files that need an account name").wait_for(timeout=30000)
            time.sleep(3)
            page.get_by_role("textbox", name="Account name").fill("Joint savings")
            page.get_by_role("button", name="Save name").click()
            page.get_by_text("Saved. Press Start Processing").wait_for(timeout=20000)
            page.get_by_role("button", name="Start Processing", exact=True).click()
            page.get_by_text("Files that need an account name").wait_for(
                state="detached", timeout=90000
            )
            b.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    c = db(data)
    assert (
        c.execute(
            "SELECT COUNT(*) FROM snapshots WHERE status='active' OR status='incomplete'"
        ).fetchone()[0]
        == 1
    )
    assert "Joint savings" in c.execute("SELECT label FROM accounts").fetchone()[0]
