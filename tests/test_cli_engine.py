"""The command line through the engine (task 3.19): a running engine, none, and two at once.
`portfolio start` is tested with real processes (engine and web app) on loopback ports."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from engine_helpers import FID, WFR, Pace, free_port, offline_ctx, pace_context
from portfolio_xray import cli
from portfolio_xray.engine.client import EngineClient
from portfolio_xray.engine.server import EmbeddedEngine
from portfolio_xray.paths import INBOX_ENV, DataPaths
from portfolio_xray.supervisor import Plan, Supervisor

ROOT = Path(__file__).parent.parent
runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))


def invoke(root, *args):
    return runner.invoke(cli.app, [*args, "--data-dir", str(root)])


def seeded(tmp_path, *files):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    for f in files:
        shutil.copy(f, paths.inbox)
    return paths


# --- with no engine: the command acts as one for its length and exits ----------------------
def test_with_no_engine_sync_does_the_run_prints_the_report_and_exits(tmp_path):
    paths = seeded(tmp_path, FID, WFR)
    r = invoke(paths.root, "sync")
    assert r.exit_code == 0, r.output
    assert f"{FID.name}: done" in r.output and "report: sync-" in r.output
    assert "$1,164,341.83" in r.output and "$134,965.02" in r.output
    port = int(os.environ["PORTFOLIO_ENGINE_PORT"])
    from portfolio_xray.engine.server import bind

    bind(port).close()  # the port is free again: nothing is left listening on it
    assert not any(t.name == "embedded-engine" for t in threading.enumerate())


# --- with an engine running: the command is its client --------------------------------------
@pytest.fixture
def running(tmp_path):
    paths = seeded(tmp_path)
    port = int(os.environ["PORTFOLIO_ENGINE_PORT"])
    emb = EmbeddedEngine(paths, offline_ctx, port=port).start()
    yield paths, emb
    emb.stop()


def test_with_an_engine_running_sync_starts_a_run_in_it_and_prints_the_report(running):
    paths, emb = running
    shutil.copy(FID, paths.inbox)
    r = invoke(paths.root, "sync")
    assert r.exit_code == 0, r.output
    assert f"{FID.name}: done" in r.output
    runs = emb.engine.db.reader().execute("SELECT COUNT(*), MIN(status) FROM sync_runs").fetchone()
    assert tuple(runs) == (1, "done")  # the run happened in that engine, not in the command
    assert emb.engine.db.reader().execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1


def test_the_other_commands_use_the_running_engine_too(running):
    paths, emb = running
    shutil.copy(FID, paths.inbox)
    assert invoke(paths.root, "sync").exit_code == 0
    out = invoke(paths.root, "accounts", "list").output
    assert "Fidelity" in out and "Unknown type" in out
    assert invoke(paths.root, "accounts", "set-type", "…2345", "401k").exit_code == 0
    assert "401k" in invoke(paths.root, "accounts", "list").output
    label_line = invoke(paths.root, "accounts", "list").output
    assert invoke(paths.root, "accounts", "name", "…2345", "Kid savings").exit_code == 0
    named = invoke(paths.root, "accounts", "list").output
    assert "Kid savings" in named and "Kid savings" not in label_line  # shown by the friendly name
    assert (
        invoke(paths.root, "accounts", "set-type", "Kid sav", "IRA").exit_code == 0
    )  # found by it
    assert invoke(paths.root, "accounts", "name", "Kid savings", "").exit_code == 0  # clears it
    assert invoke(paths.root, "accounts", "list").output.split("  ", 1)[1].startswith("Fidelity")
    assert "9 holding(s)" in invoke(paths.root, "classify", "list").output
    assert "backup written" in invoke(paths.root, "backup").output
    assert "rebuilt 1 snapshot," in invoke(paths.root, "rebuild").output
    assert invoke(paths.root, "review", "list").exit_code == 0
    assert (
        emb.engine.db.reader().execute("SELECT account_type FROM accounts").fetchone()[0] == "IRA"
    )  # the second set-type, found by the friendly name


def test_an_import_by_path_goes_to_the_running_engine(running):
    paths, emb = running
    r = invoke(paths.root, "import", str(FID))
    assert r.exit_code == 0 and "9 positions, $1,164,341.83" in r.output
    assert emb.engine.db.reader().execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 9


def test_an_import_or_rebuild_while_a_sync_runs_is_refused_in_a_sentence(tmp_path, monkeypatch):
    pace = Pace(hold_at=3)
    monkeypatch.setattr(cli, "_make_ctx", pace_context(pace))
    paths = seeded(tmp_path, WFR)
    emb = EmbeddedEngine(
        paths, pace_context(pace), port=int(os.environ["PORTFOLIO_ENGINE_PORT"])
    ).start()
    try:
        client = EngineClient(emb.url)
        client.post("/sync")
        assert pace.reached.wait(20)
        r = invoke(paths.root, "import", str(FID))
        assert r.exit_code == 2 and "A run is in progress. Try again when it finishes." in r.output
        r = invoke(paths.root, "rebuild")
        assert r.exit_code == 2 and "A run is in progress. Try again when it finishes." in r.output
        pace.release.set()
    finally:
        pace.release.set()
        emb.engine.job.join(30)
        emb.stop()


# --- two sync commands at once make one run -------------------------------------------------
def test_two_sync_commands_at_once_make_one_run(tmp_path, monkeypatch):
    pace = Pace(hold_at=2)
    monkeypatch.setattr(cli, "_make_ctx", pace_context(pace))
    paths = seeded(tmp_path, FID, WFR)
    results = {}

    def go(name):
        results[name] = invoke(paths.root, "sync")

    a = threading.Thread(target=go, args=("a",))
    a.start()
    assert pace.reached.wait(30)  # command A is the engine, and its run is mid-file
    b = threading.Thread(target=go, args=("b",))
    b.start()
    time.sleep(0.8)  # B finds A's engine and joins its run
    pace.release.set()
    a.join(60)
    b.join(60)
    assert results["a"].exit_code == 0 and results["b"].exit_code == 0, (
        results["a"].output,
        results["b"].output,
    )
    assert (
        "A run is in progress" in results["b"].output or f"{FID.name}: done" in results["b"].output
    )
    db = __import__("sqlite3").connect(paths.db)
    assert db.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2


def test_commands_starting_together_do_not_both_run_an_engine(tmp_path):
    """Real processes (the CliRunner is not safe to share between threads). Four `sync`
    commands start at once on an idle data folder: one becomes the engine, the others its
    clients or retry, and none crashes. One snapshot, one intact database."""
    paths = seeded(tmp_path, WFR)
    env = {
        **os.environ, "PORTFOLIO_NO_KEYCHAIN": "1", "PORTFOLIO_BUNDLE": str(tmp_path / "none.gz"),
        "PORTFOLIO_ENGINE_PORT": str(free_port()),
        "PORTFOLIO_PROVIDER_FIXTURE": str(
            Path(__file__).parent / "fixtures/yfinance/holdings.json"
        ),
    }  # fmt: skip
    env.pop("SEC_USER_AGENT", None)
    procs = [
        subprocess.Popen(
            [sys.executable, "-m", "portfolio_xray.cli", "sync", "--data-dir", str(paths.root)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )  # fmt: skip
        for _ in range(4)
    ]
    outs = [(p.communicate(timeout=120), p.returncode) for p in procs]
    assert all(rc == 0 for _, rc in outs), [(o[0][-200:], o[1][-200:], rc) for o, rc in outs]
    db = __import__("sqlite3").connect(paths.db)
    assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM sync_runs WHERE status='done'").fetchone()[0] >= 1
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_an_unreadable_settings_file_stops_the_command_with_the_old_message(tmp_path):
    paths = seeded(tmp_path)
    (paths.config_dir / "config.yaml").write_text("keep_processed: forever\n")
    r = invoke(paths.root, "accounts", "list")
    assert r.exit_code == 2 and "config error" in r.output


# --- portfolio start: the supervisor, with fake processes ------------------------------------
class FakeProc:
    def __init__(self, name, exits_after=None, ignore_term=False):
        self.name, self.exits_after, self.ignore_term = name, exits_after, ignore_term
        self.returncode = None
        self.events: list[str] = []
        self.polls = 0

    def poll(self):
        self.polls += 1
        if (
            self.returncode is None
            and self.exits_after is not None
            and self.polls > self.exits_after
        ):
            self.returncode = 5
        return self.returncode

    def terminate(self):
        self.events.append("terminate")
        if not self.ignore_term:
            self.returncode = 0

    def kill(self):
        self.events.append("kill")
        self.returncode = -9

    def wait(self, *a, **k):
        return self.returncode


def supervisor(engine, ui, healthy=lambda url: True, **kw):
    spawned, order = [], []

    def spawn(cmd, env=None):
        proc = engine if len(spawned) == 0 else ui
        spawned.append((list(cmd), dict(env or {})))
        order.append(proc.name)
        return proc

    plan = Plan(["engine"], ["ui"], "http://x/health", env={"A": "1"}, ui_env={"B": "2"})
    t = [0.0]

    def sleep(s):
        t[0] += s

    sup = Supervisor(plan, spawn=spawn, healthy=healthy, sleep=sleep, clock=lambda: t[0],
                     log=lambda s: None, **kw)  # fmt: skip
    return sup, spawned, order


def test_the_engine_starts_first_and_the_web_app_only_once_health_answers():
    engine, ui = FakeProc("engine"), FakeProc("ui")
    answers = iter([False, False, True])
    sup, spawned, order = supervisor(engine, ui, healthy=lambda url: next(answers))
    sup.request_stop()  # stop at the first chance after both are up
    sup.stop_requested = False
    calls = []
    real_watch = sup._watch
    sup._watch = lambda: (calls.append(len(spawned)), sup.request_stop(), real_watch())[2]
    assert sup.run() == 0
    assert order == ["engine", "ui"] and calls == [2]
    assert spawned[1][1].get("B") == "2" and spawned[0][1].get("B") is None


def test_a_stop_signal_goes_to_the_engine_first_and_the_command_waits_for_it():
    log = []

    class Slow(FakeProc):
        def terminate(self):
            log.append(f"{self.name}:terminate")
            self.returncode = 0

    engine, ui = Slow("engine"), Slow("ui")
    sup, *_ = supervisor(engine, ui)
    sup._watch = lambda: (sup.request_stop(), sup._finish(0))[1]
    assert sup.run() == 0
    assert log == ["engine:terminate", "ui:terminate"]  # the engine, then the web app


def test_an_engine_that_will_not_stop_is_killed_after_the_grace_and_the_web_app_still_stops():
    engine, ui = FakeProc("engine", ignore_term=True), FakeProc("ui")
    sup, *_ = supervisor(engine, ui, grace_engine=2.0)
    sup._watch = lambda: (sup.request_stop(), sup._finish(0))[1]
    sup.run()
    assert engine.events == ["terminate", "kill"] and ui.events == ["terminate"]


def test_either_process_ending_ends_the_command_non_zero_and_stops_the_other():
    engine, ui = FakeProc("engine"), FakeProc("ui", exits_after=3)
    sup, *_ = supervisor(engine, ui)
    assert sup.run() == 5 and engine.events == ["terminate"]
    engine, ui = FakeProc("engine", exits_after=3), FakeProc("ui")
    sup, *_ = supervisor(engine, ui)
    assert sup.run() == 5 and ui.events == ["terminate"]


def test_an_engine_that_ends_before_it_is_ready_ends_the_command_without_starting_the_web_app():
    engine, ui = FakeProc("engine", exits_after=2), FakeProc("ui")
    sup, spawned, order = supervisor(engine, ui, healthy=lambda url: False)
    assert sup.run() == 5 and order == ["engine"]


def test_an_engine_that_never_answers_is_given_up_on():
    engine, ui = FakeProc("engine"), FakeProc("ui")
    sup, spawned, order = supervisor(engine, ui, healthy=lambda url: False, health_wait=1.0)
    assert sup.run() == 1 and order == ["engine"] and engine.events == ["terminate"]


# --- portfolio start with real processes -----------------------------------------------------
def free_pair():
    return free_port(), free_port()


@pytest.fixture
def started(tmp_path):
    """`portfolio start` as a real process: the engine and the web app, on loopback ports."""
    data = tmp_path / "data"
    eport, uport = free_pair()
    env = {
        **os.environ, "PORTFOLIO_NO_KEYCHAIN": "1", "PORTFOLIO_BUNDLE": str(tmp_path / "none.gz"),
        "PORTFOLIO_PROVIDER_FIXTURE": str(
            Path(__file__).parent / "fixtures/yfinance/holdings.json"
        ),
    }  # fmt: skip
    env.pop("SEC_USER_AGENT", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "portfolio_xray.cli", "start", "--data-dir", str(data),
         "--port", str(uport), "--engine-port", str(eport)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    client = EngineClient(f"http://127.0.0.1:{eport}")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not (client.is_up() and _port_open(uport)):
        if proc.poll() is not None:
            pytest.fail(f"start ended early: {proc.stderr.read()[-300:]}")
        time.sleep(0.1)
    else:
        if not client.is_up():
            proc.kill()
            pytest.fail("start did not come up")
    paths = DataPaths.for_root(data)
    try:
        yield proc, client, paths, eport, uport
    finally:
        # a test must never leave a process behind, whatever it did to the command
        for pid in _descendants(proc.pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _port_open(port) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
        return True
    except OSError:
        return False


def _descendants(parent: int) -> list[int]:
    out = []
    for pid in _child_pids(parent):
        out += [pid, *_descendants(pid)]
    return out


def _child_pids(parent: int) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(parent)], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def test_start_brings_up_the_engine_and_the_web_app_and_stops_on_sigterm(started):
    proc, client, paths, eport, uport = started
    assert client.state()["counts"]["accounts"] == 0 and _port_open(uport)
    kids = _child_pids(proc.pid)
    assert len(kids) == 2
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(30) == 0
    assert not _port_open(eport) and not _port_open(uport)
    for pid in kids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_sigterm_during_a_run_ends_it_as_interrupted_before_the_command_exits(started, tmp_path):
    proc, client, paths, eport, uport = started
    # A statement big enough that the run is still inside it when the signal arrives.
    hdr = "institution,account,account_name,account_type,symbol,description,security_type,"
    hdr += "market_value,as_of\n"
    rows = "\n".join(
        f"Acme,A-1,Main,taxable,S{i},Stock {i},STOCK,{100 + i}.00,2026-11-20" for i in range(30000)
    )  # about 8 s of work: the signal lands inside it
    (paths.inbox / "big.csv").write_text(hdr + rows + "\n")
    started_run = client.post("/sync")
    assert started_run["started"]
    deadline = time.monotonic() + 30
    in_file = None
    while time.monotonic() < deadline:
        snap = client.get("/sync")
        in_file = next(
            (f for f in snap["files"] if f["status"] == "working" and f["done"] > 0), None
        )
        if in_file or snap["status"] != "running":
            break
        time.sleep(0.01)
    assert in_file is not None, "the run ended before the signal could be sent"
    assert in_file["done"] < in_file["total"]
    proc.send_signal(signal.SIGTERM)
    code = proc.wait(40)
    assert code == 0
    assert not _port_open(eport) and not _port_open(uport)  # both processes are gone
    import sqlite3

    db = sqlite3.connect(paths.db)
    assert (
        db.execute("SELECT status FROM sync_runs ORDER BY run_id DESC").fetchone()[0]
        == "interrupted"
    )
    assert db.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0] == 0
    assert (
        db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0
    )  # the half-built one is gone
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert (paths.inbox / "big.csv").exists()  # the file is still waiting


def test_killing_the_engine_ends_the_command_with_a_non_zero_code(started):
    proc, client, paths, eport, uport = started
    engine_pid = next(p for p in _child_pids(proc.pid) if _is_engine(p))
    os.kill(engine_pid, signal.SIGKILL)
    assert proc.wait(30) != 0
    assert not _port_open(uport)  # the web app was stopped with it


def test_killing_the_web_app_ends_the_command_with_a_non_zero_code(started):
    proc, client, paths, eport, uport = started
    ui_pid = next(p for p in _child_pids(proc.pid) if not _is_engine(p))
    streamlit = [p for p in _child_pids(ui_pid)]  # what the launcher started beneath it
    os.kill(ui_pid, signal.SIGKILL)  # the launcher dies without passing anything on
    assert proc.wait(30) != 0
    assert not client.is_up()  # the engine was stopped with it
    time.sleep(0.5)
    assert not _port_open(uport)  # and so was Streamlit, which the launcher left behind
    for pid in streamlit:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def _is_engine(pid: int) -> bool:
    cmd = subprocess.run(
        ["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True
    ).stdout
    return " engine " in cmd + " "


_ = (json, ROOT)


# --- 3.38 (e): saved classifications from the command line ------------------------------------
def test_classify_saved_and_remove_through_the_engine(tmp_path):
    paths = seeded(tmp_path, FID)
    assert invoke(paths.root, "sync").exit_code == 0
    r = invoke(paths.root, "classify", "saved")
    assert r.exit_code == 0 and "0 saved classifications" in r.output
    r = invoke(paths.root, "classify", "set", "--cusip", "59515R401", "--proxy", "VOO")
    assert r.exit_code == 0, r.output
    r = invoke(paths.root, "classify", "saved")
    assert (
        "cusip=59515R401  proxy VOO  [confirmed]" in r.output and "VANG 500 INDEX TRUST" in r.output
    )
    assert "1 saved classification" in r.output and "1 saved classifications" not in r.output
    r = invoke(paths.root, "classify", "remove", "--cusip", "59515r401")
    assert r.exit_code == 0 and "removed; " in r.output and "reclassified" in r.output
    listed = invoke(paths.root, "classify", "list").output
    assert "VANG 500 INDEX TRUST" in listed  # Unclassified again
    assert "0 saved classifications" in invoke(paths.root, "classify", "saved").output
    r = invoke(paths.root, "classify", "remove", "--cusip", "59515R401")
    assert r.exit_code == 2 and "no saved classification" in r.output
    assert invoke(paths.root, "classify", "remove").exit_code == 2


def test_portfolio_sync_during_a_run_prints_the_busy_sentence(tmp_path, monkeypatch):
    pace = Pace(hold_at=3)
    monkeypatch.setattr(cli, "_make_ctx", pace_context(pace))
    paths = seeded(tmp_path, WFR)
    emb = EmbeddedEngine(
        paths, pace_context(pace), port=int(os.environ["PORTFOLIO_ENGINE_PORT"])
    ).start()
    try:
        EngineClient(emb.url).post("/sync")
        assert pace.reached.wait(20)
        threading.Timer(1.0, pace.release.set).start()  # let the run end so the command returns
        r = invoke(paths.root, "sync")
        assert "A run is in progress; waiting for it to finish." in r.output
        assert "sync is" not in r.output and "a sync" not in r.output.lower()
    finally:
        pace.release.set()
        emb.stop()


def test_no_sentence_the_engine_writes_for_the_page_names_sync_or_processing():
    """The three sentences, and every other string the engine module `job` exposes."""
    from portfolio_xray.engine import job

    for text in (job.FAIL_REASON, job.STOPPED_REASON, job.BUSY):
        assert "sync" not in text.lower() and "processing" not in text.lower()
        assert "Start importing" not in text and "Press " not in text  # no button is named
    assert job.FAIL_REASON == "The run stopped because of an error. Start it again to try again."
    assert job.BUSY == "A run is in progress. Try again when it finishes."
