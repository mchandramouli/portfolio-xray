"""3.38 (j): the engine's sentences name neither "sync" nor "Processing" nor a button, and no
text on any view contains either word after a failed run. Real web app; the failed run is a
real one (the reports folder cannot be written), the stopped run is a real stop in an
in-process engine served to a real `portfolio ui`."""

import re
import shutil
import subprocess
import sys
import threading

import pytest

from browser_helpers import _stop, free_port, no_error_block, stack, wait_port
from engine_helpers import Pace, pace_context
from portfolio_xray.engine.client import EngineClient
from portfolio_xray.engine.job import FAIL_REASON, STOPPED_REASON
from portfolio_xray.engine.server import EmbeddedEngine
from portfolio_xray.paths import DataPaths
from test_ui_browser import SHELLS, playwright_sync
from test_ui_fixes_browser import wait_run
from test_ui_pages_browser import link, new_page
from test_ui_processing_browser import FID, WFR

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

BAD = re.compile(r"\bsync\b|processing", re.IGNORECASE)


def visible_text(page) -> str:
    return page.inner_text("body")


def test_a_failed_run_shows_the_new_sentence_and_no_view_says_sync_or_processing(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        assert st.client.post("/sync")["started"]
        assert wait_run(st)["status"] == "done"  # data exists, so Portfolio is in the menu
        reports = tmp_path / "data" / "reports"
        shutil.rmtree(reports)
        reports.write_text("not a folder")  # the next run cannot write its report and fails
        st.drop(FID)
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).click()
            page.get_by_text(FAIL_REASON, exact=True).wait_for(timeout=120000)
            snap = st.client.get("/sync")
            assert snap["status"] == "failed" and snap["reason"] == FAIL_REASON
            no_error_block(page)
            views = {"Import": visible_text(page)}
            for name in ("Portfolio", "App settings", "Account settings"):
                link(page, name).click()
                page.get_by_role("heading").first.wait_for(timeout=30000)
                page.wait_for_timeout(1500)
                no_error_block(page)
                views[name] = visible_text(page)
            for name, text in views.items():
                assert not BAD.search(text), (name, BAD.search(text).group(0))
            b.close()


def test_the_setup_view_names_neither_word(tmp_path):
    with stack(tmp_path / "data", contact=False) as st:
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_text("a contact for the SEC").wait_for(timeout=40000)
            assert not BAD.search(visible_text(page))
            no_error_block(page)
            b.close()


def test_a_stopped_run_shows_the_new_sentence_on_the_import_view(tmp_path):
    pace = Pace()
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    shutil.copy(WFR, paths.inbox)
    eport, uport = free_port(), free_port()
    import os

    env = {k: v for k, v in os.environ.items() if k not in ("SEC_USER_AGENT", "PORTFOLIO_DATA_DIR")}
    env["PORTFOLIO_NO_KEYCHAIN"] = "1"
    emb = EmbeddedEngine(paths, pace_context(pace), port=eport).start()
    ui = None
    try:
        client = EngineClient(f"http://127.0.0.1:{eport}")
        client.post("/settings/contact", {"contact": "Test Person x@example.invalid"})
        ui = subprocess.Popen(
            [sys.executable, "-m", "portfolio_xray.cli", "ui", "--port", str(uport)],
            env={**env, "PORTFOLIO_ENGINE_URL": f"http://127.0.0.1:{eport}"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        wait_port(uport)
        pace.hold(3)
        assert client.post("/sync")["started"]
        assert pace.reached.wait(30)
        stopper = threading.Thread(target=lambda: emb.engine.job.stop(30))
        stopper.start()
        pace.release.set()
        stopper.join(40)
        assert client.get("/sync")["status"] == "interrupted"
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(f"http://127.0.0.1:{uport}")
            page.get_by_text(STOPPED_REASON, exact=True).wait_for(timeout=60000)
            assert not BAD.search(visible_text(page))
            b.close()
    finally:
        pace.release.set()
        if ui is not None:
            _stop(ui, 5)
        emb.stop()
