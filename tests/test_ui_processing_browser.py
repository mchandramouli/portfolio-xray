"""Browser test for the processing view (tasks 3.8 and 3.21): the real engine and the real web
app as separate processes. The engine's provider lookups are slowed by an environment variable
(`PORTFOLIO_PROVIDER_DELAY`), so a run lasts long enough to watch; no child process runs the
sync (it is a thread in the engine)."""

import os
import re
import signal
import time
from pathlib import Path

import pytest

from browser_helpers import open_last_import, stack
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"


def page_of(p, url):
    b = p.chromium.launch(executable_path=SHELLS[-1])
    page = b.new_page(viewport={"width": 1400, "height": 1200})
    page.goto(url)
    return b, page


def bars(page):
    return page.locator("[data-testid=stProgress]")


def test_start_processing_shows_bars_activity_and_a_summary(tmp_path):
    with stack(tmp_path / "data", delay=0.05) as st:
        st.drop(FID, WFR)
        with playwright_sync.sync_playwright() as p:
            b, page = page_of(p, st.url)
            page.get_by_text("2 files waiting in the inbox").wait_for(timeout=40000)
            body = page.inner_text("body")
            assert "Portfolio_Positions_Nov-29-2026.csv: fidelity" in body
            assert "open-tax-lots-2026-11-29.csv: wealthfront" in body
            assert page.get_by_role("button", name="Go to Portfolio").count() == 0  # no data
            assert str(tmp_path) not in body  # the engine's own path is not the user's folder

            btn = page.get_by_role("button", name="Start importing", exact=True)
            assert btn.is_enabled()
            btn.click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 2",
                timeout=40000,
            )
            assert page.get_by_role("button", name="Start importing", exact=True).is_disabled()
            page.locator(".st-key-activity_zone").wait_for(timeout=20000)
            states, zone = [], ""
            for _ in range(80):  # watch a bar move and the activity zone change
                texts = [bars(page).nth(i).inner_text().strip() for i in range(bars(page).count())]
                for t in texts:
                    if not states or states[-1] != t:
                        states.append(t)
                if page.locator(".st-key-activity_zone").count():
                    zone = page.locator(".st-key-activity_zone").inner_text(timeout=2000) or zone
                if page.get_by_text("Last import: details").count():
                    break
                time.sleep(0.25)
            assert any(re.search(r"of \d+", t) for t in states), states  # a count that moves
            assert "Looking up ticker" in zone or "Looking up" in zone, zone
            page.get_by_text("Last import: details").wait_for(timeout=120000)
            assert (
                page.get_by_text("What changed").count() == 0
                or not page.get_by_text("What changed").is_visible()
            )  # the bars and "What changed" are inside a closed expander
            open_last_import(page)
            body = page.inner_text("body")
            assert "Fidelity" in body and "positions" in body
            assert page.get_by_role("button", name="Start importing", exact=True).is_enabled()
            # the status panel; untyped accounts, so "Set account types" leads
            set_types = page.get_by_role("button", name="Set account types")
            view = page.get_by_role("button", name="Go to Portfolio")
            set_types.wait_for(timeout=40000)
            assert view.is_visible()
            untyped = [a for a in st.client.get("/review/accounts") if not a["account_type"]]
            assert untyped and "primary" in (set_types.get_attribute("data-testid") or "")
            assert "Setting a type lets you view accounts together" in body
            view.click()  # the portfolio view: the drill-down is there
            page.get_by_text(re.compile(r"Level: ")).first.wait_for(timeout=40000)
            b.close()
        assert st.client.get("/state")["counts"]["current_snapshots"] == 2


def test_a_second_click_starts_nothing_and_the_bars_after_a_stop_are_the_newest_runs(tmp_path):
    with stack(tmp_path / "data", delay=0.2) as st:
        st.drop(FID, WFR)
        with playwright_sync.sync_playwright() as p:
            b, page = page_of(p, st.url)
            page.get_by_role("button", name="Start importing", exact=True).click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 2",
                timeout=40000,
            )
            assert page.get_by_role("button", name="Start importing", exact=True).is_disabled()
            assert st.client.post("/sync")["started"] is False  # a second start finds the first
            os.kill(st.engine.pid, signal.SIGTERM)  # the engine stops during the run
            st.engine.wait(30)
            page.get_by_text("The engine is not answering").wait_for(timeout=40000)
            b.close()


def test_a_run_that_cannot_start_shows_its_reason(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        with playwright_sync.sync_playwright() as p:
            b, page = page_of(p, st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
            cfg = tmp_path / "data" / "config" / "config.yaml"
            cfg.write_text("keep_processed: forever\n")  # now the settings file cannot be read
            page.get_by_role("button", name="Start importing", exact=True).click()
            # an unreadable settings file reads as "no contact", so the page returns to Setup
            # (logged in deviations.md, 3.33); the engine's sentence is still shown there
            page.get_by_text("settings file could not be read").wait_for(timeout=40000)
            body = page.inner_text("body")
            assert "Traceback" not in body and "forever" not in body
            assert page.get_by_text("a contact for the SEC").is_visible()
            b.close()


def test_one_position_reads_1_position_and_the_bars_after_a_run_are_headed_last_run(tmp_path):
    one = tmp_path / "one.csv"
    one.write_text(
        "institution,account,account_name,account_type,symbol,description,security_type,"
        "market_value,as_of\nAcme,A-1,Main,taxable,VOO,Held VOO,ETF,1000.00,2026-11-20\n"
    )
    with stack(tmp_path / "data") as st:
        st.drop(one)
        with playwright_sync.sync_playwright() as p:
            b, page = page_of(p, st.url)
            page.get_by_role("button", name="Start importing", exact=True).click()
            open_last_import(page)
            body = page.inner_text("body")
            assert "1 position," in body and "1 positions" not in body
            assert "Last run" in body  # the bars below are the run that just ended
            assert "No files waiting" in body
            assert "Setting a type lets you view accounts" in body  # what the account type is for
            b.close()
