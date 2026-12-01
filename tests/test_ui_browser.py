"""One browser smoke test: drill down by table clicks, back up by breadcrumb.

Runs the real Streamlit app against a fixture database. The table is drawn on a canvas, so
rows are clicked by position. Skipped when no Chromium is installed.
"""

import glob
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

_PATTERNS = (
    "Library/Caches/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell",
    ".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell",
)
SHELLS = sorted(g for pat in _PATTERNS for g in glob.glob(str(Path.home() / pat)))

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

HEADER = (
    "institution,account,account_name,account_type,symbol,description,security_type,"
    "market_value,as_of\n"
)
ROWS = """\
Acme,A-1,Main,taxable,AAA,Alpha Corp,STOCK,5000.00,2026-11-20
Acme,A-1,Main,taxable,BBB,Beta Corp,STOCK,3000.00,2026-11-20
Acme,A-1,Main,taxable,,Sweep cash,CASH,1000.00,2026-11-20
Acme,A-1,Main,taxable,,Treasury note 0.25% 11/15/2030,BOND,2000.00,2026-11-20
"""

RAW = {
    "AAA": {"info": {"quoteType": "EQUITY", "longName": "Alpha Corp", "sector": "Technology",
                     "country": "United States", "marketCap": 50_000_000_000}, "fund": None},
    "BBB": {"info": {"quoteType": "EQUITY", "longName": "Beta Corp", "sector": "Energy",
                     "country": "United States", "marketCap": 5_000_000_000}, "fund": None},
}  # fmt: skip


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def app_url(tmp_path_factory):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    data = tmp_path_factory.mktemp("uidata")
    f = data / "in.csv"
    f.write_text(HEADER + ROWS)
    ctx = cli.make_context(data, FixedSalt("t"), RAW.get)
    assert import_file(ctx.repo, ctx.accounts, ctx.classifier, f).status == "imported"
    ctx.repo.close()

    port = free_port()
    app = Path(__file__).parent.parent / "src/portfolio_xray/ui/app.py"
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(app), "--server.headless", "true",
         "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        env={**__import__("os").environ, "PORTFOLIO_DATA_DIR": str(data)},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.fail("streamlit did not start")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def level(page) -> str:
    txt = page.get_by_text(re.compile(r"Level: ")).first.inner_text()
    return re.search(r"Level: (.+?)\.", txt).group(1)


def click_first_row(page, expect: str) -> None:
    time.sleep(1.5)
    canvas = page.locator("[data-testid='stDataFrame'] canvas").first
    canvas.scroll_into_view_if_needed()  # the panels above push the table down the page
    time.sleep(0.3)
    box = canvas.bounding_box()
    page.mouse.click(box["x"] + 15, box["y"] + 45)
    page.wait_for_function(
        "t => document.body.innerText.includes('Level: ' + t)", arg=expect, timeout=10000
    )


def test_drill_down_by_table_and_up_by_breadcrumb(app_url):
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(app_url)
        page.get_by_text(re.compile(r"Level: ")).first.wait_for(timeout=30000)
        assert level(page) == "Asset class"
        assert "not clickable" in page.inner_text("body")

        click_first_row(page, "Region")  # US Equity
        click_first_row(page, "Cap")  # US
        click_first_row(page, "Style")  # Large
        click_first_row(page, "Sector")  # Blend
        assert level(page) == "Sector"

        crumbs = page.locator("[data-testid='stHorizontalBlock']").first.locator(
            "button:not([disabled])"
        )
        for expect in ("Style", "Cap", "Region", "Asset class"):
            crumbs.nth(crumbs.count() - 1).click()
            page.wait_for_function(
                "t => document.body.innerText.includes('Level: ' + t)", arg=expect, timeout=10000
            )
        assert level(page) == "Asset class"

        page.get_by_role("tab", name="Coverage").click()
        page.get_by_text("Dollars by method").wait_for(timeout=10000)
        assert "Accounts" in page.inner_text("body")
        b.close()
