"""Browser test for the Classify screen: classify a holding, it leaves Unclassified at once,
stays classified after a later statement, and a hand-written entry in the file survives.

Runs the real Streamlit app against a fixture database. Skipped when no Chromium is installed.
"""

import json
import time
from pathlib import Path

import pytest
import yaml

from browser_helpers import click_grid_row, open_portfolio, press_ok
from test_ui_browser import RAW, SHELLS, playwright_sync

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

HEADER = (
    "institution,account,account_name,account_type,symbol,description,security_type,"
    "market_value,as_of\n"
)
ROWS = """\
Acme,A-1,Main,taxable,AAA,Alpha Corp,STOCK,5000.00,{d}
Acme,A-1,Main,taxable,BBB,Beta Corp,STOCK,3000.00,{d}
Acme,A-1,Main,taxable,,Mystery Fund,MUTUAL_FUND,2000.00,{d}
"""
HAND = {"match": {"symbol": "ZZZ"}, "proxy": "AAA", "status": "estimate"}
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


def write(path: Path, d: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HEADER + ROWS.format(d=d))
    return path


@pytest.fixture
def env(tmp_path):
    from browser_helpers import stack

    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "overrides.yaml").write_text(yaml.safe_dump({"overrides": [HAND]}))
    answers = tmp_path / "answers.json"  # the engine answers provider lookups from this file
    answers.write_text(json.dumps({**RECORDED, **RAW}))
    with stack(tmp_path, fixture=answers) as st:
        write(tmp_path / "inbox" / "a.csv", "2026-11-20")  # dropped in the inbox, like a user
        st.client.post("/sync")
        assert wait_run(st)["status"] == "done"
        yield tmp_path, st.url, st


def unclassified_dollars(st) -> int:
    rows = st.client.get("/exposures")
    cols = rows["columns"]
    m, v = cols.index("method"), cols.index("value_cents")
    return sum(r[v] for r in rows["rows"] if r[m] == "unclassified")


def wait_run(st, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if st.client.get("/sync")["status"] in ("done", "failed", "interrupted"):
            return st.client.get("/sync")
        time.sleep(0.1)
    raise AssertionError("the run did not finish")


def test_classify_screen_end_to_end(env):
    data, url, st = env
    assert unclassified_dollars(st) == 200000
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1000})
        open_portfolio(page, url)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_text("Click a row to classify that holding.").wait_for(timeout=30000)
        click_grid_row(page, "symbol", 0)  # the one Unclassified holding: its modal opens
        page.get_by_role("dialog").get_by_role("heading", name="Mystery Fund").wait_for(
            timeout=30000
        )
        box = page.get_by_role("dialog").get_by_label("Public fund ticker to classify it as")
        box.fill("VTI")
        box.press("Enter")  # commit the text before the click
        page.get_by_role("dialog").get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("dialog").get_by_text("Classified: Mystery Fund.").wait_for(timeout=30000)
        press_ok(page)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_text("Nothing is Unclassified.").wait_for(timeout=10000)
        b.close()

    assert unclassified_dollars(st) == 0  # left Unclassified at once, no re-import
    saved = yaml.safe_load((data / "config" / "overrides.yaml").read_text())["overrides"]
    assert HAND in saved  # the hand-written entry survived
    assert {
        "match": {"description": "Mystery Fund"},
        "proxy": "VTI",
        "status": "confirmed",
    } in saved

    # a later statement, processed by the same running engine with no restart: the entry applies
    write(data / "inbox" / "b.csv", "2026-12-20")
    st.client.post("/sync")
    assert wait_run(st)["status"] == "done"
    assert unclassified_dollars(st) == 0
