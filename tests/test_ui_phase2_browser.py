"""Browser smoke test for the Top names and Overlap views, and the Coverage additions.

Runs the real Streamlit app against a database built from recorded filings (Wells Fargo sample
through look-through). Skipped when no Chromium is installed.
"""

import re
import sqlite3

import pytest

from browser_helpers import open_portfolio
from p2world import build_world
from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config
from portfolio_xray.importer import import_file
from test_rebuild import WF
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")


@pytest.fixture(scope="module")
def app_url(tmp_path_factory):
    from browser_helpers import stack

    data = tmp_path_factory.mktemp("p2ui")
    repo, clf, _ = build_world()  # recorded filings; built offline before any engine runs
    assert import_file(repo, Accounts(repo, FixedSalt("t"), Config()), clf, WF).status == "imported"
    disk = sqlite3.connect(str(data / "portfolio.db"))
    repo.conn.backup(disk)
    disk.close()
    with stack(data) as st:
        yield st.url


def test_top_names_overlap_and_coverage_views(app_url):
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1000})
        open_portfolio(page, app_url)

        page.get_by_role("tab", name="Top names").click()
        page.get_by_text(re.compile(r"^(Top 25 of [\d,]+ names|Names)$")).wait_for(timeout=30000)
        page.get_by_text("One line per company across every fund").wait_for(timeout=10000)
        assert page.get_by_text("No look-through data yet").count() == 0

        page.get_by_role("tab", name="Overlap").click()
        page.get_by_text("Fund overlap").wait_for(timeout=30000)
        page.get_by_text("Share of the smaller fund's stock dollars").wait_for(timeout=10000)
        page.locator(".js-plotly-plot:visible").first.wait_for(timeout=30000)
        assert page.get_by_text("Overlap needs at least two funds").count() == 0

        page.get_by_role("tab", name="Coverage").click()
        page.get_by_text("How each dollar was classified").wait_for(timeout=30000)
        page.get_by_text("Details", exact=True).click()  # the rest of the coverage is under it
        page.get_by_text("Look-through by fund").wait_for(timeout=10000)
        page.get_by_text("Dollars classified by look-through, proxy or manual entry").wait_for(
            timeout=10000
        )
        b.close()
