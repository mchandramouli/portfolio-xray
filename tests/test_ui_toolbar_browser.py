"""Task 3.31 (d): the page has no Deploy button and no developer menu. Deploy offers to publish
the app to Streamlit's cloud; the default toolbar mode shows it on localhost."""

import pytest

from browser_helpers import stack
from test_ui_browser import SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")


def test_the_page_has_no_deploy_button_and_no_main_menu(tmp_path):
    with stack(tmp_path / "data") as st:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport={"width": 1400, "height": 1000})
            page.goto(st.url)
            page.get_by_role("button", name="Start Processing", exact=True).wait_for(timeout=40000)
            page.wait_for_timeout(1500)  # the toolbar is drawn after the page body
            assert page.get_by_text("Deploy", exact=True).count() == 0
            assert page.locator("[data-testid=stMainMenu]").count() == 0
            assert page.locator("[data-testid=stAppDeployButton]").count() == 0
            b.close()
