"""Browser tests on a real engine plus the real web app, as separate processes (task 3.21).

`stack(data_dir)` starts `portfolio engine` (offline: provider answers from a recording, an
optional delay per lookup, no keychain, the shipped bundle off) and `portfolio ui`, waits for
both, and stops them. The web app is given the engine's address and no data path. Nothing here
sets `PORTFOLIO_SYNC_COMMAND`: the sync is a thread in the engine, slowed by `delay`.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from portfolio_xray.engine.client import EngineClient

FIXTURES = Path(__file__).parent / "fixtures"
RECORDED = FIXTURES / "yfinance/holdings.json"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 60.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.2)
    pytest.fail(f"nothing listened on {port}")


def _stop(proc: subprocess.Popen, grace: float = 20.0) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class Stack:
    def __init__(self, data: Path, url: str, client: EngineClient, engine, ui, eport: int):
        self.data, self.url, self.client, self.engine, self.ui, self.eport = (
            data, url, client, engine, ui, eport,
        )  # fmt: skip

    def drop(self, *files: Path, as_name: str | None = None) -> None:
        inbox = self.data / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        for f in files:
            (inbox / (as_name or f.name)).write_bytes(Path(f).read_bytes())


@contextmanager
def stack(
    data: Path,
    *,
    delay: float = 0.0,
    fixture: Path | None = None,
    env: dict | None = None,
    contact: bool = True,
):
    eport, uport = free_port(), free_port()
    base = {
        k: v for k, v in os.environ.items() if k not in ("SEC_USER_AGENT", "PORTFOLIO_DATA_DIR")
    }
    eng_env = {
        **base, "PORTFOLIO_NO_KEYCHAIN": "1", "PORTFOLIO_BUNDLE": str(data.parent / "none.gz"),
        "PORTFOLIO_PROVIDER_FIXTURE": str(fixture or RECORDED), "PORTFOLIO_HTTP_OFFLINE": "1",
        **(env or {}),
    }  # fmt: skip
    if delay:
        eng_env["PORTFOLIO_PROVIDER_DELAY"] = str(delay)
    engine = subprocess.Popen(
        [sys.executable, "-m", "portfolio_xray.cli", "engine", "--data-dir", str(data),
         "--port", str(eport)],
        env=eng_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    client = EngineClient(f"http://127.0.0.1:{eport}")
    ui = None
    try:
        end = time.monotonic() + 60
        while time.monotonic() < end and not client.is_up():
            if engine.poll() is not None:
                pytest.fail("the engine ended early")
            time.sleep(0.1)
        ui = subprocess.Popen(
            [sys.executable, "-m", "portfolio_xray.cli", "ui", "--port", str(uport)],
            env={**base, "PORTFOLIO_ENGINE_URL": f"http://127.0.0.1:{eport}"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        wait_port(uport)
        if contact:  # a placeholder, so the page is past Setup; first-run tests pass False
            client.post("/settings/contact", {"contact": "Test Person x@example.invalid"})
        yield Stack(data, f"http://127.0.0.1:{uport}", client, engine, ui, eport)
    finally:
        if ui is not None:
            _stop(ui, 5)
        _stop(engine, 20)
        client.close()


def no_error_block(page) -> None:
    """Streamlit draws an uncaught exception as a `stException` block; none may be on a view."""
    found = page.locator("[data-testid=stException]")
    assert found.count() == 0, "an error block is on the page: " + found.first.inner_text()[:300]


def open_portfolio(page, url: str) -> None:
    """Open the app and go to the Portfolio view the way a returning user does: the app opens on
    Import, whose "Go to Portfolio" button leads to the tabs."""
    page.goto(url)
    page.get_by_role("button", name="Go to Portfolio").click(timeout=30000)
    page.get_by_role("tab", name="Allocation").wait_for(timeout=30000)
    no_error_block(page)


def open_last_import(page, timeout: int = 120000) -> None:
    """After a run the bars and "What changed" are inside the closed expander "Last import:
    details". Wait for it and open it. The end of a run redraws the whole page once, which can
    close it again, so the click is repeated until "What changed" is shown."""
    head = page.get_by_text("Last import: details", exact=True)
    head.wait_for(timeout=timeout)
    shown = page.get_by_text("What changed")
    for _ in range(8):
        time.sleep(1.5)
        if shown.count() and shown.first.is_visible():
            no_error_block(page)
            return
        head.click()
    shown.first.wait_for(timeout=10000)
    no_error_block(page)
