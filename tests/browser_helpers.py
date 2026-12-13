"""Browser tests on a real engine plus the real web app, as separate processes (task 3.21).

`stack(data_dir)` starts `portfolio engine` (offline: provider answers from a recording, an
optional delay per lookup, no keychain, the shipped bundle off) and `portfolio ui`, waits for
both, and stops them. The web app is given the engine's address and no data path. Nothing here
sets `PORTFOLIO_SYNC_COMMAND`: the sync is a thread in the engine, slowed by `delay`.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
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
        self.calls: list[tuple[str, str]] = []  # (method, path) the web app sent; see `stack`
        self.slow: dict[str, float] = {}  # path -> seconds the counting proxy adds
        self.bodies: list[tuple[str, str, str]] = []  # (method, path, body) of each non-GET call
        self.refuse: dict[str, str] = {}  # path -> sentence: a non-GET call is refused with it

    def calls_to(self, path: str, since: int = 0) -> int:
        """How many calls to `path` the web app made after the first `since` calls."""
        return sum(1 for _, p in self.calls[since:] if p == path)

    def drop(self, *files: Path, as_name: str | None = None) -> None:
        inbox = self.data / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        for f in files:
            (inbox / (as_name or f.name)).write_bytes(Path(f).read_bytes())


@contextmanager
def counting_proxy(
    target: str,
    calls: list,
    slow: dict | None = None,
    refuse: dict | None = None,
    bodies: list | None = None,
):
    """A small server in this process that passes every request to the engine at `target` and
    appends (method, path) to `calls`. The web app is pointed at it, so a test counts the
    calls the page makes to the engine instead of reading logs. `slow` maps a path to seconds
    added before the engine is asked for a write (not a read: the page reads at the start of every
    run), so a test can make an action last long enough to watch.
    `refuse` maps a path to a sentence: the call is answered 400 with that sentence and never
    reaches the engine. `bodies` gets (method, path, body text) for every call other than GET."""
    http = httpx.Client(base_url=target, timeout=60, trust_env=False)

    class Handler(BaseHTTPRequestHandler):
        def _pass(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(size) if size else None
            path = self.path.split("?")[0]
            calls.append((self.command, path))
            if bodies is not None and self.command != "GET":
                bodies.append((self.command, path, (body or b"").decode()))
            if slow and slow.get(path) and self.command != "GET":  # only a write is slowed
                time.sleep(slow[path])
            if refuse and refuse.get(path) and self.command != "GET":
                body = json.dumps({"error": refuse[path]}).encode()
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            skip = {"host", "content-length", "connection", "accept-encoding"}
            head = {k: v for k, v in self.headers.items() if k.lower() not in skip}
            r = http.request(self.command, self.path, content=body, headers=head)
            self.send_response(r.status_code)
            self.send_header("Content-Type", r.headers.get("content-type", "application/json"))
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)

        do_GET = do_POST = do_DELETE = do_PUT = _pass

        def log_message(self, *args) -> None:  # silent
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        http.close()


@contextmanager
def stack(
    data: Path,
    *,
    delay: float = 0.0,
    fixture: Path | None = None,
    env: dict | None = None,
    contact: bool = True,
    count_calls: bool = False,
    ui_env: dict | None = None,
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
    calls: list = []
    slow: dict = {}
    refuse: dict = {}
    bodies: list = []
    pending = (
        counting_proxy(f"http://127.0.0.1:{eport}", calls, slow, refuse, bodies)
        if count_calls
        else None
    )
    try:
        end = time.monotonic() + 60
        while time.monotonic() < end and not client.is_up():
            if engine.poll() is not None:
                pytest.fail("the engine ended early")
            time.sleep(0.1)
        seen_by_ui = pending.__enter__() if pending else f"http://127.0.0.1:{eport}"
        ui = subprocess.Popen(
            [sys.executable, "-m", "portfolio_xray.cli", "ui", "--port", str(uport)],
            env={**base, "PORTFOLIO_ENGINE_URL": seen_by_ui, **(ui_env or {})},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        wait_port(uport)
        if contact:  # a placeholder, so the page is past Setup; first-run tests pass False
            client.post("/settings/contact", {"contact": "Test Person x@example.invalid"})
        made = Stack(data, f"http://127.0.0.1:{uport}", client, engine, ui, eport)
        made.calls, made.slow, made.refuse, made.bodies = calls, slow, refuse, bodies
        yield made
    finally:
        if ui is not None:
            _stop(ui, 5)
        if pending is not None:
            pending.__exit__(None, None, None)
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


class Runs:
    """Counts the script runs the browser is told about. Streamlit sends a `script_finished`
    message at the end of each run: a full run ends FINISHED_SUCCESSFULLY (or early for a
    rerun), a fragment run FINISHED_FRAGMENT_RUN_SUCCESSFULLY. Read from the page's own
    websocket, so the test counts runs and does not infer them."""

    def __init__(self, page):
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

        self.full = self.fragment = 0
        self._msg = ForwardMsg
        page.on("websocket", lambda ws: ws.on("framereceived", self._frame))

    def _frame(self, payload) -> None:
        if not isinstance(payload, bytes):
            return
        try:
            msg = self._msg.FromString(payload)
        except Exception:  # not a forward message
            return
        if msg.WhichOneof("type") != "script_finished":
            return
        if msg.script_finished == self._msg.FINISHED_FRAGMENT_RUN_SUCCESSFULLY:
            self.fragment += 1
        elif msg.script_finished == self._msg.FINISHED_SUCCESSFULLY:
            self.full += 1

    def mark(self) -> tuple[int, int]:
        return self.full, self.fragment

    def since(self, mark: tuple[int, int]) -> tuple[int, int]:
        """(full runs, fragment runs) since `mark`."""
        return self.full - mark[0], self.fragment - mark[1]


WATCH_JS = """() => {
  window.__seen = window.__seen || new Set();
  window.__t = window.__t || {};
  const scan = () => {
    for (const e of document.querySelectorAll('[data-testid=stSpinner]'))
      window.__seen.add(e.textContent.trim());
    for (const e of document.querySelectorAll('[data-testid=stAlert]')) {
      const m = e.querySelector('[data-testid=stMarkdownContainer]');
      if (m) window.__seen.add(m.textContent.trim());
    }
    for (const h of document.querySelectorAll('h3')) {
      const k = h.textContent.trim();
      if (window.__t.down && !(k in window.__t)) window.__t[k] = performance.now();
    }
  };
  new MutationObserver(scan).observe(document.body, {childList: true, subtree: true,
                                                      characterData: true});
  document.addEventListener('pointerdown', () => {
    window.__t = {down: performance.now()}; window.__seen = new Set();
  }, true);
}"""


def watch_page(page) -> None:
    """Record, in the page, every spinner text drawn and the time each h3 appears after the last
    pointer press (`window.__seen`, `window.__t`), so a test sees what was drawn between two
    polls and times a redraw to the millisecond."""
    page.evaluate(WATCH_JS)


TIMELINE_JS = """([line, result]) => {
  const main = document.querySelector('[data-testid=stMain]');
  const alerts = () => [...document.querySelectorAll('[data-testid=stAlert]')].map(e => ({
    e, text: (e.querySelector('[data-testid=stMarkdownContainer]') || e).textContent.trim()}));
  const inside = r => !!r && r.top >= 0 && r.bottom <= window.innerHeight;
  window.__tl = {down: null, press: null, frames: []};
  document.addEventListener('pointerdown', ev => {
    if (window.__tl.down !== null) return;
    window.__tl.down = performance.now();
    const b = ev.target.closest && ev.target.closest('button');
    const r = b && b.getBoundingClientRect();
    window.__tl.press = {scroll: main.scrollTop, height: window.innerHeight,
                         pageHeight: main.scrollHeight,
                         btnTop: r ? r.top : null, btnBottom: r ? r.bottom : null};
  }, true);
  const tick = () => {
    if (window.__tl.down !== null) {
      const a = alerts();
      const l = a.find(x => x.text === line), res = a.filter(x => x.text.startsWith(result));
      const lr = l && l.e.getBoundingClientRect(), rr = res[0] && res[0].e.getBoundingClientRect();
      window.__tl.frames.push([performance.now() - window.__tl.down, !!l, res.length > 0,
        document.querySelector('[role=tab][aria-selected=true]')?.textContent.trim(),
        inside(lr), inside(rr), res.length, main.scrollTop, main.scrollHeight, main.clientHeight,
        lr ? lr.top : null, rr ? rr.top : null]);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}"""


def record_timeline(page, line: str, result: str) -> None:
    """From now, sample the page on every animation frame once the pointer has been pressed. A
    frame is [ms since the press, `line` is on the page, a message starting with `result` is on
    the page, the open tab, the line is inside the window, the result is inside the window, how
    many results there are, the page's scrollTop, scrollHeight, clientHeight, the line's top,
    the result's top]. The press is the first `pointerdown` after this call; where it was and
    the scroll at that moment are in `timeline_press`. Inside the window means the top is at or
    below 0 and the bottom at or above the window's height."""
    page.evaluate(TIMELINE_JS, [line, result])


def timeline(page) -> list:
    return page.evaluate("() => window.__tl.frames")


def timeline_press(page) -> dict:
    return page.evaluate("() => window.__tl.press")


def timeline_summary(frames: list, inside: bool = False) -> dict:
    """When the line first appeared, when the result first appeared, the longest stretch with
    neither from the first appearance of the line to the result (the time before the line first
    appears is `line_at`, checked on its own), when the line was last seen, and the tabs that
    were open. With `inside`, "on the page" means "on the page and inside the window"."""
    li, ri = (4, 5) if inside else (1, 2)
    line_at = next((f[0] for f in frames if f[li]), None)
    result_at = next((f[0] for f in frames if f[ri]), None)
    gap, run_start = 0.0, None
    for f in frames:
        t = f[0]
        if line_at is None or t < line_at:
            continue
        if result_at is not None and t > result_at:
            break
        if not f[li] and not f[ri]:
            run_start = t if run_start is None else run_start
            gap = max(gap, t - run_start)
        else:
            run_start = None
    last_line = max((f[0] for f in frames if f[li]), default=None)
    return {
        "line_at": line_at,
        "result_at": result_at,
        "gap_ms": gap,
        "last_line": last_line,
        "tabs": {f[3] for f in frames},
    }


def press_ok(page, timeout: int = 20000) -> None:
    """Close the Save / Remove modal (3.40c): its result is shown until OK is pressed. Waits for
    the modal to be gone and the page to be drawn again."""
    page.get_by_role("button", name="OK", exact=True).click(timeout=timeout)
    page.locator("[role=dialog]").wait_for(state="detached", timeout=timeout)
    no_error_block(page)


MODAL_JS = """([line, result]) => {
  const main = document.querySelector('[data-testid=stMain]');
  window.__md = {down: null, press: null, frames: []};
  document.addEventListener('pointerdown', ev => {
    if (window.__md.down !== null) return;
    window.__md.down = performance.now();
    const b = ev.target.closest && ev.target.closest('button');
    const r = b && b.getBoundingClientRect();
    window.__md.press = {scroll: main.scrollTop, height: window.innerHeight,
      pageHeight: main.scrollHeight, btnTop: r ? r.top : null, btnBottom: r ? r.bottom : null};
  }, true);
  const tick = () => {
    if (window.__md.down !== null) {
      const d = document.querySelector('[role=dialog]');
      const r = d && d.getBoundingClientRect();
      const text = e => (e.querySelector('[data-testid=stMarkdownContainer]') || e)
        .textContent.trim();
      const alerts = d ? [...d.querySelectorAll('[data-testid=stAlert]')].map(text) : [];
      window.__md.frames.push([performance.now() - window.__md.down, !!d,
        alerts.some(x => x === line), alerts.some(x => x.startsWith(result)),
        !!r && r.top >= 0 && r.bottom <= window.innerHeight, main.scrollTop, main.scrollHeight,
        main.clientHeight,
        document.querySelector('[role=tab][aria-selected=true]')?.textContent.trim(),
        !!d && [...d.querySelectorAll('button')].some(b => b.textContent.trim() === 'OK')]);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}"""


def record_modal(page, line: str, result: str) -> None:
    """From now, sample the page on every animation frame once the pointer has been pressed. A
    frame is [ms since the press, a modal is open, `line` is in it, a message starting with
    `result` is in it, the modal is inside the window (top at or below 0, bottom at or above the
    window's height), scrollTop, scrollHeight, clientHeight, the open tab, OK is in the modal].
    The press is the first `pointerdown` after this call."""
    page.evaluate(MODAL_JS, [line, result])


def modal_frames(page) -> list:
    return page.evaluate("() => window.__md.frames")


def modal_press(page) -> dict:
    return page.evaluate("() => window.__md.press")


def non_get(st, since: int = 0) -> int:
    """How many calls other than GET the web app has sent to the engine (after the first `since`),
    from the counting proxy: a save, a remove or any other write."""
    return sum(1 for m, _ in st.calls[since:] if m != "GET")


def grid_index(page, first_header: str) -> int:
    """Which visible grid (as the click helpers count them) has this first header. Each grid
    has a second, empty canvas, so a position is found from the header row, not assumed."""
    canvases = page.locator("[data-testid='stDataFrame']:visible canvas")
    for i in range(canvases.count()):
        heads = canvases.nth(i).evaluate(
            "e => [...e.querySelectorAll('th')].map(t => t.textContent)"
        )
        if heads and heads[0].startswith(first_header):
            return i
    raise AssertionError(f"no grid starts with {first_header!r}")


def click_grid_row(page, first_header: str, row: int = 0, x: int = 100) -> float:
    """Click row `row` of the visible grid whose first header starts with `first_header`, the way
    a person does: the pointer is put on the grid and left a moment first (a click on a grid that
    is being drawn is lost). Headers and rows are 35 px high. Returns the page's scrollTop just
    before the click."""
    time.sleep(1.2)
    canvas = page.locator("[data-testid='stDataFrame']:visible canvas").nth(
        grid_index(page, first_header)
    )
    canvas.scroll_into_view_if_needed()
    time.sleep(0.5)
    box = canvas.bounding_box()
    px, py = box["x"] + x, box["y"] + 54 + 35 * row
    page.mouse.move(px, py)
    time.sleep(0.6)
    scroll = page.evaluate("() => document.querySelector('[data-testid=stMain]').scrollTop")
    page.mouse.click(px, py)
    return scroll
