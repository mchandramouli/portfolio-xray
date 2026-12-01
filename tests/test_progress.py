"""Progress (tasks 3.6 and 3.16): what a sync reports while it runs, held in memory and read by
the API. Offline."""

import json
import re
import shutil
import threading
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.progress import MemorySink, TeeSink, eta_text, friendly, mask_name, scrub
from portfolio_xray.sync import InboxFile, run_sync

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
AMOUNT = re.compile(r"\d\.\d")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


def make(tmp_path):
    return cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get)


class Watcher:
    """Wraps a sink and records a snapshot of its state after every event."""

    def __init__(self, inner):
        self.inner, self.seen = inner, []

    def __getattr__(self, name):
        real = getattr(self.inner, name)

        def call(*a, **k):
            out = real(*a, **k)
            snap = self.inner.snapshot()
            self.seen.append(
                (
                    name,
                    {
                        f["name"]: (f["status"], f["step"], f["done"], f["total"])
                        for f in snap["files"]
                    },
                )
            )
            return out

        return call


def test_each_file_goes_waiting_working_done_one_after_another(tmp_path):
    ctx = make(tmp_path)
    for f in (FID, WFR):
        shutil.copy(f, ctx.paths.inbox)
    w = Watcher(MemorySink())
    run_sync(ctx, sink=w)
    history = {n: [] for n in (FID.name, WFR.name)}
    for _, state in w.seen:
        for n, (status, *_rest) in state.items():
            if not history[n] or history[n][-1] != status:
                history[n].append(status)
    assert history[FID.name] == ["waiting", "working", "done"]
    assert history[WFR.name] == ["waiting", "working", "done"]
    first, second = sorted((FID.name, WFR.name), key=str.lower)
    first_working = next(s for _, s in w.seen if s[first][0] == "working")
    assert first_working[second][0] == "waiting"
    second_working = next(s for _, s in w.seen if s[second][0] == "working")
    assert second_working[first][0] == "done"


def test_counts_advance_and_end_full(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    w = Watcher(MemorySink())
    run_sync(ctx, sink=w)
    dones = [s[WFR.name][2] for _, s in w.seen if s[WFR.name][3] == 99]
    assert dones == sorted(dones) and dones[0] == 0 and dones[-1] == 99
    assert len(set(dones)) > 50  # a bar that moves position by position
    final = w.inner.snapshot()
    assert final["status"] == "done"
    assert (final["files"][0]["status"], final["files"][0]["done"]) == ("done", 99)


def test_the_snapshot_carries_files_stage_activity_reason_and_summary(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(FID, ctx.paths.inbox)
    (ctx.paths.inbox / "garbage.csv").write_text("a,b\n1,2\n")
    sink = MemorySink()
    run_sync(ctx, sink=sink)
    s = sink.snapshot()
    assert set(s) == {
        "run_id",
        "status",
        "started_at",
        "files",
        "stage",
        "activity",
        "reason",
        "summary",
    }
    by = {f["name"]: f for f in s["files"]}
    assert by["garbage.csv"]["status"] == "failed" and "no plugin" in by["garbage.csv"]["detail"]
    assert by[FID.name]["status"] == "done" and by[FID.name]["source_id"] == "fidelity"
    assert s["summary"]["files"] and s["stage"] is None


def test_activity_names_tickers_and_never_an_amount_or_an_account(tmp_path):
    ctx = make(tmp_path)
    for f in (FID, WFR):
        shutil.copy(f, ctx.paths.inbox)
    sink = MemorySink()
    run_sync(ctx, sink=sink)
    lines = sink.snapshot(last=200)["activity"]
    assert any(t.startswith("Looking up ticker ") for t in lines)
    blob = "\n".join(lines)
    assert "$" not in blob and "12345" not in blob and "@" not in blob and not AMOUNT.search(blob)
    values = [r[0] for r in ctx.repo.conn.execute("SELECT market_value_cents FROM positions")]
    assert not any(str(v) in blob for v in values if v and v > 99999)


def test_file_names_hide_long_digit_runs():
    assert mask_name("Statement_1234567890.csv") == "Statement_••••••7890.csv"
    assert mask_name("Positions_Nov-29-2026.csv") == "Positions_Nov-29-2026.csv"
    sink = MemorySink()
    sink.run_started(1, [InboxFile("Stmt_1234567890.csv", Path("x"), 1, "h", None)])
    assert sink.snapshot()["files"][0]["name"] == "Stmt_••••••7890.csv"


def test_slow_steps_show_a_count_and_an_estimate():
    t = [0.0]
    sink = MemorySink(clock=lambda: t[0])
    sink.run_started(1, [InboxFile("a.csv", Path("a.csv"), 10, "h", "fidelity")])
    sink.file_status("a.csv", "working", "reading")
    sink.stage("VXUS identifiers", 0, 1240)
    for done in (100, 200):
        t[0] += 20.0
        sink.stage("VXUS identifiers", done, 1240)
    s = sink.snapshot()
    assert s["stage"]["done"] == 200 and s["stage"]["total"] == 1240
    assert s["stage"]["eta_seconds"] == int(40 / 200 * 1040)
    assert s["stage"]["eta_text"] == "about 3 minutes left"
    assert s["activity"][0] == "Looking up 1,240 identifiers for fund series VXUS"
    assert any("1,240" in x and "left" in x for x in s["activity"][1:])
    assert s["files"][0]["step"] == "looking up funds"
    sink.stage("VXUS identifiers", 1240, 1240)
    assert sink.snapshot()["stage"] is None


def test_wording_helpers():
    assert eta_text(30) == "less than a minute left" and eta_text(300) == "about 5 minutes left"
    assert friendly("sector data", 50) == "Looking up sector data for 50 securities"
    assert friendly("reference set IVV", 9).startswith("Building the size and style lists from IVV")


def test_the_activity_log_keeps_only_the_latest_lines():
    sink = MemorySink()
    sink.run_started(1, [])
    for i in range(500):
        sink.activity(f"Looking up ticker T{i}...")
    lines = sink.snapshot(last=1000)["activity"]
    assert len(lines) == 200 and lines[-1] == "Looking up ticker T499..."
    assert sink.snapshot()["activity"][-1] == "Looking up ticker T499..."


def test_a_repeated_line_is_said_once():
    sink = MemorySink()
    sink.run_started(1, [])
    for _ in range(3):
        sink.activity("Looking up ticker AAPL...")
    assert sink.snapshot()["activity"] == ["Looking up ticker AAPL..."]


def test_an_amount_shaped_string_is_scrubbed_everywhere_it_could_enter():
    sink = MemorySink()
    sink.run_started(1, [InboxFile("a.csv", Path("a.csv"), 1, "h", None)])
    sink.activity("fell from 1,234.56 to 12.30")
    sink.file_finished("a.csv", "held", "total value fell from $9,999.00")
    s = sink.snapshot()
    assert "[amount]" in s["activity"][0] and "[amount]" in s["files"][0]["detail"]
    assert not AMOUNT.search(json.dumps(s))
    assert scrub("position count fell from 99 to 4") == "position count fell from 99 to 4"


def test_an_unfinished_file_goes_back_to_waiting_when_the_run_is_interrupted():
    sink = MemorySink()
    sink.run_started(
        1,
        [
            InboxFile("a.csv", Path("a"), 1, "h1", None),
            InboxFile("b.csv", Path("b"), 1, "h2", None),
        ],
    )
    sink.file_status("a.csv", "working", "classifying")
    sink.file_counts("a.csv", 4, 9)
    sink.run_finished("interrupted", {})
    s = sink.snapshot()
    assert s["status"] == "interrupted"
    assert [(f["status"], f["done"]) for f in s["files"]] == [("waiting", 0), ("waiting", 0)]


def test_the_sink_never_blocks_a_reader_while_the_run_writes(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    sink = MemorySink()
    worst, stop = [0.0], threading.Event()

    def poll():
        import time

        while not stop.is_set():
            t = time.perf_counter()
            sink.snapshot()
            worst[0] = max(worst[0], time.perf_counter() - t)
            time.sleep(0.001)  # a client polls; it does not spin

    th = threading.Thread(target=poll)
    th.start()
    try:
        run_sync(ctx, sink=sink)
    finally:
        stop.set()
        th.join()
    assert worst[0] < 0.05


def test_one_failing_sink_does_not_stop_the_run_or_the_others(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)

    class Broken:
        def __getattr__(self, name):
            def boom(*a, **k):
                raise RuntimeError("sink down")

            return boom

    sink = MemorySink()
    run_sync(ctx, sink=TeeSink(Broken(), sink))
    assert sink.snapshot()["files"][0]["status"] == "done"


def test_nothing_in_progress_holds_the_contact_or_an_account_number(tmp_path, monkeypatch):
    from portfolio_xray.http import HttpClient, Recorder

    monkeypatch.setenv("SEC_USER_AGENT", "Test Person person@example.invalid")
    offline = HttpClient(mode="replay", recorder=Recorder(tmp_path / "none"))
    ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get, http=offline)
    shutil.copy(FID, ctx.paths.inbox)
    sink = MemorySink()
    run_sync(ctx, sink=sink)
    blob = json.dumps(sink.snapshot(last=500))
    assert "person@example" not in blob and "12345" not in blob
