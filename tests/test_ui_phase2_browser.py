"""Browser smoke test for the Top names and Overlap views, and the Coverage additions.

Runs the real Streamlit app against a database built from recorded filings (Wells Fargo sample
through look-through). Skipped when no Chromium is installed.
"""

import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from p2world import build_world
from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config
from portfolio_xray.importer import import_file
from test_rebuild import WF
from test_ui_browser import SHELLS, free_port, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")


@pytest.fixture(scope="module")
def app_url(tmp_path_factory):
    data = tmp_path_factory.mktemp("p2ui")
    repo, clf, _ = build_world()
    assert import_file(repo, Accounts(repo, FixedSalt("t"), Config()), clf, WF).status == "imported"
    disk = sqlite3.connect(str(data / "portfolio.db"))
    repo.conn.backup(disk)
    disk.close()
    port = free_port()
    app = Path(__file__).parent.parent / "src/portfolio_xray/ui/app.py"
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(app), "--server.headless", "true",
         "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        env={**os.environ, "PORTFOLIO_DATA_DIR": str(data)},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.fail("streamlit did not start")
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_top_names_overlap_and_coverage_views(app_url):
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(app_url)

        page.get_by_role("tab", name="Top names").click()
        page.get_by_text("Largest underlying names").wait_for(timeout=30000)
        page.get_by_text("One line per company across every fund").wait_for(timeout=10000)
        assert page.get_by_text("No look-through data yet").count() == 0

        page.get_by_role("tab", name="Overlap").click()
        page.get_by_text("Fund overlap").wait_for(timeout=30000)
        page.get_by_text("Share of the smaller fund's stock dollars").wait_for(timeout=10000)
        page.locator(".js-plotly-plot:visible").first.wait_for(timeout=30000)
        assert page.get_by_text("Overlap needs at least two funds").count() == 0

        page.get_by_role("tab", name="Coverage").click()
        page.get_by_text("Look-through by fund").wait_for(timeout=30000)
        page.get_by_text("Dollars classified by look-through, proxy or manual entry").wait_for(
            timeout=10000
        )
        b.close()
