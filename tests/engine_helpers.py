"""Helpers for tests that run the engine in-process: an offline engine, a gate that holds a run
at a chosen position, and polling. No real port, no child process."""

from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from portfolio_xray.accounts import FixedSalt
from portfolio_xray.engine.app import CLIENT_HEADER, create_app
from portfolio_xray.engine.context import build_context
from portfolio_xray.http import HttpClient, NotRecorded, Recorder
from portfolio_xray.paths import DataPaths

HERE = Path(__file__).parent
B = HERE / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
WSC = B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv"
WFA = B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls"
RECORDED = json.loads((HERE / "fixtures/yfinance/holdings.json").read_text())
HEADERS = {CLIENT_HEADER: "test"}
LOOPBACK = "http://127.0.0.1:8502"  # a test client says it is on loopback, like a real one


class NoNetwork(HttpClient):
    """Replay-only: counts what it is asked for and refuses it."""

    def __init__(self, tmp: Path):
        super().__init__(mode="replay", recorder=Recorder(tmp))
        self.asked: list[str] = []

    def _send(self, method, url, params, body):
        self.asked.append(url)
        raise NotRecorded(f"offline: {method} {url}")


class Gate:
    """Holds a run at a chosen position of a chosen call until released, so a test can read,
    write or stop while the run is demonstrably in the middle of a file."""

    def __init__(self, at: int = 5):
        self.at = at
        self.reached = threading.Event()
        self.release = threading.Event()
        self.hits = 0

    def __call__(self) -> None:
        self.hits += 1
        if self.hits == self.at:
            self.reached.set()
            self.release.wait(60)


def slow_fetch(gate: Gate | None = None, pause: float = 0.0):
    """A provider lookup that answers from the recording, after a pause or at a gate."""

    def fetch(ticker):
        if gate is not None:
            gate()
        if pause:
            time.sleep(pause)
        return RECORDED.get(ticker)

    return fetch


class Pace:
    """Slows a run down at every position, and can hold it at one, so a test can look at,
    write to or stop a run that is demonstrably in the middle of a file. Installed in the
    classifier, which the importer calls once per position."""

    def __init__(self, hold_at: int | None = None, delay: float = 0.0):
        self.hold_at, self.delay = hold_at, delay
        self.count = 0
        self.reached = threading.Event()
        self.release = threading.Event()

    def hold(self, at: int) -> None:
        """Hold the next run at its `at`-th position. Clears the state of an earlier hold."""
        self.count, self.hold_at = 0, at
        self.reached.clear()
        self.release.clear()

    def __call__(self) -> None:
        self.count += 1
        if self.delay:
            time.sleep(self.delay)
        if self.hold_at is not None and self.count == self.hold_at:
            self.reached.set()
            self.release.wait(60)


def pace_context(pace: Pace):
    """A context factory whose classifier calls `pace` once per position."""

    def make(p, repo):
        ctx = build_context(p, repo, FixedSalt("s"), RECORDED.get, http=NoNetwork(p.root / ".none"))
        real = ctx.classifier.classify_position

        def slow(*a, **k):
            pace()
            return real(*a, **k)

        ctx.classifier.classify_position = slow
        return ctx

    return make


def make_app(tmp_path, fetch=None, make_ctx=None, **kw):
    paths = DataPaths.for_root(tmp_path / "data")
    offline = NoNetwork(tmp_path / "no-recordings")  # a saved contact must still reach nothing

    def ctx(p, repo):
        return build_context(p, repo, FixedSalt("s"), fetch or RECORDED.get, http=offline)

    return paths, create_app(paths, make_ctx or ctx, **kw)


def engine_client(tmp_path, fetch=None, make_ctx=None):
    """(TestClient, paths): an offline engine, started."""
    paths, app = make_app(tmp_path, fetch, make_ctx)
    c = TestClient(app, headers=HEADERS, base_url=LOOPBACK)
    c.__enter__()
    c.paths = paths
    return c


def drop(paths: DataPaths, *files: Path, as_name: str | None = None) -> None:
    paths.ensure()
    for f in files:
        shutil.copy(f, paths.inbox / (as_name or f.name))


def wait_for(cond, timeout: float = 30.0, every: float = 0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = cond()
        if v:
            return v
        time.sleep(every)
    raise AssertionError("timed out")


def wait_done(c: TestClient, timeout: float = 60.0) -> dict:
    return wait_for(
        lambda: (s := c.get("/sync").json())["status"] in ("done", "failed", "interrupted") and s,
        timeout,
    )


def free_port() -> int:
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def offline_ctx(paths, repo):
    """A context for a command that runs its own engine in a test: recorded provider answers,
    a fixed salt, and an HTTP client that refuses everything."""
    return build_context(
        paths, repo, FixedSalt("t"), RECORDED.get, http=NoNetwork(paths.root / ".none")
    )
