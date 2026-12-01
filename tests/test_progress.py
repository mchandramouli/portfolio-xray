"""Progress events (task 3.6): what a sync writes while it runs, as the web app will read it."""

import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.progress import DbSink, TeeSink, eta_text, friendly, mask_name
from portfolio_xray.sync import InboxFile, run_sync

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


def make(tmp_path):
    return cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get)


def reader(ctx):
    c = sqlite3.connect(f"file:{ctx.paths.db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def files_now(c, run_id):
    return {
        r["name"]: dict(r)
        for r in c.execute("SELECT * FROM sync_files WHERE run_id = ? ORDER BY position", (run_id,))
    }


class Watcher:
    """A sink wrapper that reads the database, like the web app, after every event."""

    def __init__(self, ctx, inner):
        self.ctx, self.inner, self.seen = ctx, inner, []
        self.reader = reader(ctx)

    def __getattr__(self, name):
        real = getattr(self.inner, name)

        def call(*a, **k):
            out = real(*a, **k)
            if self.inner.run_id:
                f = files_now(self.reader, self.inner.run_id)
                self.seen.append(
                    (
                        name,
                        {n: (r["status"], r["step"], r["done"], r["total"]) for n, r in f.items()},
                    )
                )
            return out

        return call


def test_a_reader_sees_each_file_go_waiting_working_done(tmp_path):
    ctx = make(tmp_path)
    for f in (FID, WFR):
        shutil.copy(f, ctx.paths.inbox)
    w = Watcher(ctx, DbSink(ctx.paths.db, min_gap=0, lock_wait=0.001))
    run_sync(ctx, sink=w)
    history = {n: [] for n in (FID.name, WFR.name)}
    for _, state in w.seen:
        for n, (status, *_rest) in state.items():
            if not history[n] or history[n][-1] != status:
                history[n].append(status)
    assert history[FID.name] == ["waiting", "working", "done"]
    assert history[WFR.name] == ["waiting", "working", "done"]
    # files go one after another: while the first works, the second is still waiting
    order = sorted((FID.name, WFR.name), key=str.lower)  # the inbox is read by lowercase name
    first, second = order
    first_working = next(s for _, s in w.seen if s[first][0] == "working")
    assert first_working[second][0] == "waiting"
    second_working = next(s for _, s in w.seen if s[second][0] == "working")
    assert second_working[first][0] == "done"


def test_counts_advance_and_end_full(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    w = Watcher(ctx, DbSink(ctx.paths.db, min_gap=0, lock_wait=0.001))
    run_sync(ctx, sink=w)
    dones = [s[WFR.name][2] for _, s in w.seen if s[WFR.name][3] == 99]
    assert dones == sorted(dones) and dones[0] == 0 and dones[-1] == 99
    assert len(set(dones)) > 5  # a bar that moves
    final = files_now(reader(ctx), 1)[WFR.name]
    assert (final["status"], final["done"], final["total"]) == ("done", 99, 99)


def test_the_run_row_records_stage_and_clears_it_at_the_end(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    r = reader(ctx).execute("SELECT * FROM sync_runs").fetchone()
    assert (
        r["status"] == "done"
        and r["heartbeat_at"]
        and r["stage"] is None
        and r["eta_seconds"] is None
    )


def test_a_held_file_and_a_failed_file_carry_their_reason(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(FID, ctx.paths.inbox)
    (ctx.paths.inbox / "garbage.csv").write_text("a,b\n1,2\n")
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    f = files_now(reader(ctx), 1)
    assert f["garbage.csv"]["status"] == "failed" and "no plugin" in f["garbage.csv"]["detail"]
    assert f[FID.name]["status"] == "done" and f[FID.name]["source_id"] == "fidelity"


def test_activity_lines_name_tickers_and_never_values_or_accounts(tmp_path):
    ctx = make(tmp_path)
    for f in (FID, WFR):
        shutil.copy(f, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    lines = [
        r[0] for r in reader(ctx).execute("SELECT text FROM sync_activity ORDER BY activity_id")
    ]
    assert any(t.startswith("Looking up ticker ") for t in lines)
    blob = "\n".join(lines)
    assert "$" not in blob and "12345" not in blob and "@" not in blob
    assert not any(
        c.isdigit() for t in lines for c in t if t.startswith("Looking up ticker ")
    )  # tickers here have none
    ctx.repo.conn.execute("SELECT 1")


def test_activity_never_contains_an_amount_even_when_the_statement_has_one(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    import re

    rows = [r[0] for r in ctx.repo.conn.execute("SELECT market_value_cents FROM positions")]
    lines = "\n".join(r[0] for r in reader(ctx).execute("SELECT text FROM sync_activity"))
    assert not re.search(r"\d{1,3}(,\d{3})+\.\d\d", lines)
    assert not any(str(v) in lines for v in rows if v and v > 99999)


def test_file_names_hide_long_digit_runs():
    assert mask_name("Statement_1234567890.csv") == "Statement_••••••7890.csv"
    assert mask_name("Positions_Nov-29-2026.csv") == "Positions_Nov-29-2026.csv"


def test_slow_steps_show_a_count_and_an_estimate(tmp_path):
    ctx = make(tmp_path)
    ctx.repo.start_sync_run()
    t = [0.0]
    sink = DbSink(ctx.paths.db, clock=lambda: t[0], sleep=lambda s: None)
    sink.run_started(1, [InboxFile("a.csv", Path("a.csv"), 10, "h", "fidelity")])
    sink.file_status("a.csv", "working", "reading")
    sink.stage("VXUS identifiers", 0, 1240)
    for done in (100, 200):
        t[0] += 20.0
        sink.stage("VXUS identifiers", done, 1240)
    c = reader(ctx)
    run = c.execute("SELECT * FROM sync_runs").fetchone()
    assert (run["stage"], run["stage_done"], run["stage_total"]) == ("VXUS identifiers", 200, 1240)
    assert run["eta_seconds"] == int(40 / 200 * 1040)
    lines = [r[0] for r in c.execute("SELECT text FROM sync_activity ORDER BY activity_id")]
    assert lines[0] == "Looking up 1,240 identifiers for fund series VXUS"
    assert any("1,240" in x and "left" in x for x in lines[1:])
    assert files_now(c, 1)["a.csv"]["step"] == "looking up funds"
    sink.stage("VXUS identifiers", 1240, 1240)
    assert c.execute("SELECT stage, eta_seconds FROM sync_runs").fetchone()[:] == (None, None)
    sink.run_finished("done", {})


def test_an_estimate_is_not_shown_for_a_short_step_or_before_a_rate_exists():
    assert eta_text(30) == "less than a minute left" and eta_text(300) == "about 5 minutes left"
    assert friendly("sector data", 50) == "Looking up sector data for 50 securities"
    assert friendly("reference set IVV", 9).startswith("Building the size and style lists from IVV")


def test_the_activity_log_is_trimmed_to_the_latest_lines(tmp_path):
    ctx = make(tmp_path)
    ctx.repo.start_sync_run()
    sink = DbSink(ctx.paths.db, clock=iter(range(10**6)).__next__, sleep=lambda s: None)
    sink.run_started(1, [])
    for i in range(500):
        sink.activity(f"Looking up ticker T{i}...")
    sink._write(final=True)
    n = reader(ctx).execute("SELECT COUNT(*) FROM sync_activity").fetchone()[0]
    assert 190 <= n <= 220
    last = (
        reader(ctx)
        .execute("SELECT text FROM sync_activity ORDER BY activity_id DESC")
        .fetchone()[0]
    )
    assert last == "Looking up ticker T499..."
    sink.run_finished("done", {})


def test_progress_does_not_block_or_lose_state_when_the_database_is_locked(tmp_path):
    ctx = make(tmp_path)
    ctx.repo.start_sync_run()
    t = [0.0]
    sink = DbSink(ctx.paths.db, clock=lambda: t[0], sleep=lambda s: None, lock_wait=0.01)
    sink.run_started(1, [InboxFile("a.csv", Path("a.csv"), 10, "h", None)])
    blocker = sqlite3.connect(ctx.paths.db, timeout=1)
    blocker.execute("BEGIN IMMEDIATE")  # another writer holds the lock
    t[0] += 5
    sink.file_status("a.csv", "working", "reading")  # routine write: skipped, not an error
    sink.activity("Looking up ticker XYZ...")
    assert files_now(reader(ctx), 1)["a.csv"]["status"] == "waiting"
    blocker.rollback()
    blocker.close()
    t[0] += 5
    sink.file_counts("a.csv", 3, 9)  # the next write catches up
    row = files_now(reader(ctx), 1)["a.csv"]
    assert (row["status"], row["done"], row["total"]) == ("working", 3, 9)
    assert (
        reader(ctx).execute("SELECT text FROM sync_activity").fetchone()[0]
        == "Looking up ticker XYZ..."
    )
    sink.run_finished("done", {})


def test_a_stubbed_slow_sync_can_be_read_from_another_thread(tmp_path):
    """The web app is another process; here another thread with its own read-only connection."""
    ctx = make(tmp_path)
    shutil.copy(FID, ctx.paths.inbox)
    shutil.copy(WFR, ctx.paths.inbox)
    seen, stop = set(), threading.Event()

    def poll():
        c = reader(ctx)
        while not stop.is_set():
            try:
                for r in c.execute("SELECT status FROM sync_files"):
                    seen.add(r[0])
            except sqlite3.OperationalError:
                pass

    th = threading.Thread(target=poll)
    th.start()
    try:
        run_sync(ctx, sink=DbSink(ctx.paths.db))
    finally:
        stop.set()
        th.join()
    assert {"waiting", "done"} <= seen


def test_one_failing_sink_does_not_stop_the_run_or_the_others(tmp_path):
    ctx = make(tmp_path)
    shutil.copy(WFR, ctx.paths.inbox)

    class Broken:
        def __getattr__(self, name):
            def boom(*a, **k):
                raise RuntimeError("sink down")

            return boom

    run_sync(ctx, sink=TeeSink(Broken(), DbSink(ctx.paths.db)))
    assert files_now(reader(ctx), 1)[WFR.name]["status"] == "done"


def test_nothing_in_the_progress_tables_holds_the_contact_or_an_account_number(
    tmp_path, monkeypatch
):
    from portfolio_xray.http import HttpClient, Recorder

    monkeypatch.setenv("SEC_USER_AGENT", "Test Person person@example.invalid")
    offline = HttpClient(mode="replay", recorder=Recorder(tmp_path / "none"))  # never the network
    ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get, http=offline)
    shutil.copy(FID, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    c = reader(ctx)
    blob = "".join(
        str(tuple(r))
        for t in ("sync_files", "sync_activity", "sync_runs")
        for r in c.execute(f"SELECT * FROM {t}")  # noqa: S608
    )
    assert "person@example" not in blob and "12345" not in blob
