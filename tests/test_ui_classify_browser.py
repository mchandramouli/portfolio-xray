"""Browser test for the Classify screen: classify a holding, it leaves Unclassified at once,
stays classified after a later statement, and a hand-written entry in the file survives.

Runs the real Streamlit app against a fixture database. Skipped when no Chromium is installed.
"""

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from test_ui_browser import RAW, SHELLS, free_port, playwright_sync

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
    path.write_text(HEADER + ROWS.format(d=d))
    return path


@pytest.fixture
def env(tmp_path):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "overrides.yaml").write_text(yaml.safe_dump({"overrides": [HAND]}))
    answers = tmp_path / "answers.json"  # the app answers provider lookups from this file
    answers.write_text(json.dumps({**RECORDED, **RAW}))
    ctx = cli.make_context(tmp_path, FixedSalt("t"), json.loads(answers.read_text()).get)
    first = write(tmp_path / "a.csv", "2026-11-20")
    assert import_file(ctx.repo, ctx.accounts, ctx.classifier, first).status == "imported"
    ctx.repo.close()

    eport, port = free_port(), free_port()
    engine = subprocess.Popen(
        [sys.executable, "-m", "portfolio_xray.cli", "engine", "--data-dir", str(tmp_path),
         "--port", str(eport)],
        env={**__import__("os").environ, "PORTFOLIO_PROVIDER_FIXTURE": str(answers),
             "PORTFOLIO_NO_KEYCHAIN": "1", "PORTFOLIO_BUNDLE": str(tmp_path / "none.gz")},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    from portfolio_xray.engine.client import EngineClient

    for _ in range(100):
        if EngineClient(f"http://127.0.0.1:{eport}").is_up():
            break
        time.sleep(0.2)
    app = Path(__file__).parent.parent / "src/portfolio_xray/ui/app.py"
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", str(app), "--server.headless", "true",
         "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        env={
            **__import__("os").environ,
            "PORTFOLIO_DATA_DIR": str(tmp_path),
            "PORTFOLIO_PROVIDER_FIXTURE": str(answers),
            "PORTFOLIO_ENGINE_URL": f"http://127.0.0.1:{eport}",
        },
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
        yield tmp_path, f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        engine.terminate()
        engine.wait(timeout=30)


def unclassified_dollars(data) -> int:
    from portfolio_xray.ui import queries as q

    conn = q.connect_readonly(data / "portfolio.db")
    return int(q.load_exposures(conn).query("method == 'unclassified'")["value_cents"].sum())


def test_classify_screen_end_to_end(env):
    data, url = env
    assert unclassified_dollars(data) == 200000
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(url)
        page.get_by_role("tab", name="Classify").click()
        box = page.get_by_label("Public fund ticker to classify it as")
        box.wait_for(timeout=30000)
        box.fill("VTI")
        box.press("Enter")  # commit the text before the click
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_text("Saved Mystery Fund. Classified.").wait_for(timeout=30000)
        page.get_by_role("tab", name="Classify").click()
        page.get_by_text("Nothing is Unclassified.").wait_for(timeout=10000)
        b.close()

    assert unclassified_dollars(data) == 0  # left Unclassified at once, no re-import
    saved = yaml.safe_load((data / "config" / "overrides.yaml").read_text())["overrides"]
    assert HAND in saved  # the hand-written entry survived
    assert {
        "match": {"description": "Mystery Fund"},
        "proxy": "VTI",
        "status": "confirmed",
    } in saved

    # a later statement: the entry applies, nothing is Unclassified
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    ctx = cli.make_context(data, FixedSalt("t"), {**RECORDED, **RAW}.get)  # the engine has stopped
    later = write(data / "b.csv", "2026-12-20")
    assert import_file(ctx.repo, ctx.accounts, ctx.classifier, later).status == "imported"
    ctx.repo.close()
    assert unclassified_dollars(data) == 0
