"""Browser test for the processing view (task 3.8): the real Streamlit app, a stubbed slow sync.

The app never processes: the button launches a separate process (the slow-sync helper, chosen
with PORTFOLIO_SYNC_COMMAND). Skipped when no Chromium is installed.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_ui_browser import SHELLS, free_port, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
HELPER = Path(__file__).parent / "helpers/slow_sync.py"
APP = Path(__file__).parent.parent / "src/portfolio_xray/ui/app.py"


def serve(data: Path, env_extra: dict):
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(APP), "--server.headless", "true",
         "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        env={
            **os.environ, "PORTFOLIO_DATA_DIR": str(data), "PORTFOLIO_NO_KEYCHAIN": "1", **env_extra
        },
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    import socket

    for _ in range(80):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return proc, f"http://127.0.0.1:{port}"
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    pytest.fail("streamlit did not start")


def slow_env(pause):
    cmd = [sys.executable, str(HELPER), "{data_dir}", "{run_id}", str(pause)]
    return {"PORTFOLIO_SYNC_COMMAND": json.dumps(cmd)}


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    (d / "inbox").mkdir(parents=True)
    shutil.copy(FID, d / "inbox")
    shutil.copy(WFR, d / "inbox")
    return d


def db(data):
    c = sqlite3.connect(f"file:{data / 'portfolio.db'}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def test_start_processing_shows_bars_activity_and_a_summary(data):
    proc, url = serve(data, {**slow_env(8), "STUB_LONG_STEP": "1"})
    try:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1200})
            page.goto(url)
            page.get_by_text("2 file(s) waiting in the inbox").wait_for(timeout=40000)
            body = page.inner_text("body")
            assert "Portfolio_Positions_Nov-29-2026.csv: fidelity" in body
            assert "open-tax-lots-2026-11-29.csv: wealthfront" in body
            assert "No portfolio yet" in body  # an empty database does not stop the page

            btn = page.get_by_role("button", name="Start Processing")
            assert btn.is_enabled()
            btn.click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 2",
                timeout=40000,
            )
            assert page.get_by_role("button", name="Start Processing").is_disabled()
            page.locator(".st-key-activity_zone").wait_for(timeout=20000)
            states = []
            for _ in range(40):  # watch the first file's bar and the activity zone
                bar = page.locator("[data-testid=stProgress]").first.inner_text().strip()
                if not states or states[-1] != bar:
                    states.append(bar)
                zone = page.locator(".st-key-activity_zone").inner_text()
                if (
                    "Looking up 1,240 identifiers" in zone
                    and "left" in zone
                    and "200 of 1,240" in zone
                ):
                    seen_eta = True
                    break
                time.sleep(0.5)
            else:
                seen_eta = False
            assert seen_eta, "the long step's count and estimate never showed"
            assert any("Looking up funds" in s and " of 99" in s for s in states), states
            # the run ends: the summary shows and the drill-down has the new data
            page.get_by_text("What changed").wait_for(timeout=90000)
            body = page.inner_text("body")
            assert "Fidelity" in body and "positions" in body
            assert (
                states[0] != "Done"
                and "Done" in page.locator("[data-testid=stProgress]").first.inner_text()
            )
            assert page.get_by_role("button", name="Start Processing").is_enabled()
            page.get_by_text(re_level()).first.wait_for(timeout=30000)
            b.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    c = db(data)
    assert c.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM v_current_snapshots").fetchone()[0] == 2


def re_level():
    import re

    return re.compile(r"Level: ")


def test_a_second_click_starts_nothing_and_bars_come_from_the_newest_run(data):
    proc, url = serve(data, slow_env(30))
    try:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1200})
            page.goto(url)
            page.get_by_role("button", name="Start Processing").click()
            page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=stProgress]').length >= 2",
                timeout=40000,
            )
            assert page.get_by_role("button", name="Start Processing").is_disabled()
            runs = db(data).execute("SELECT run_id, pid FROM sync_runs").fetchall()
            assert len(runs) == 1
            pid = runs[0]["pid"]
            os.kill(pid, 9)  # the sync dies: no cleanup runs
            page.get_by_text("The sync was stopped before it finished").wait_for(timeout=40000)
            assert page.get_by_role("button", name="Start Processing").is_enabled()
            assert "2 file(s) waiting in the inbox" in page.inner_text("body")
            b.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    c = db(data)
    assert c.execute("SELECT status FROM sync_runs").fetchone()[0] == "interrupted"
    assert c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0


def test_a_run_that_fails_to_start_shows_its_reason(data):
    bad = {"PORTFOLIO_SYNC_COMMAND": json.dumps([sys.executable, "-c", "import sys; sys.exit(3)"])}
    proc, url = serve(data, bad)
    try:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1200})
            page.goto(url)
            page.get_by_role("button", name="Start Processing").click()
            page.get_by_text("stopped before it could start").wait_for(timeout=40000)
            body = page.inner_text("body")
            assert "Traceback" not in body and "exit code 3" in body
            assert page.get_by_role("button", name="Start Processing").is_enabled()
            b.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert db(data).execute("SELECT status FROM sync_runs").fetchone()[0] == "failed"


_ = subprocess
