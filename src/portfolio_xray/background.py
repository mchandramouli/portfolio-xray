"""Start a sync in the background and keep to one at a time.

`start_processing` is what the web app's button calls: it takes the one-run claim in the
database, starts `portfolio sync` as a separate detached process, and returns at once.

Who is alive is decided by an OS file lock (`synclock`) that the sync process holds while it
runs, not by a process id. A run row that says "running" with nobody holding the lock is stale
(the app or container stopped): it is marked interrupted, its half-imported snapshots are
discarded and its unfinished files show as waiting again.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .db.repo import Repo
from .paths import INBOX_ENV, DataPaths
from .synclock import RunLock, is_held, locks_enforced

LOCK_NAME = "sync.lock"
START_GRACE = 30.0  # seconds a claimed run may take to start before it counts as dead
HEARTBEAT_LIMIT = 60.0  # without a lock to test (no fcntl), a run silent this long is dead


class SyncBusy(RuntimeError):
    """Another sync is running."""

    def __init__(self, run_id: int | None = None):
        super().__init__("a sync is already running")
        self.run_id = run_id


@dataclass(frozen=True)
class StartResult:
    run_id: int
    started: bool  # False: a sync was already running and nothing was launched


def lock_path(paths: DataPaths) -> Path:
    return paths.root / LOCK_NAME


def _age(ts: str | None, now: datetime) -> float | None:
    if not ts:
        return None
    return (now - datetime.fromisoformat(ts)).total_seconds()


def make_is_stale(
    paths: DataPaths,
    *,
    grace: float = START_GRACE,
    heartbeat_limit: float = HEARTBEAT_LIMIT,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[object], bool]:
    def is_stale(row) -> bool:
        # On a mount that does not enforce locks "nobody holds it" proves nothing: a live run
        # would be called dead and its half-built snapshot discarded under it. Use the heartbeat.
        held = is_held(lock_path(paths)) if locks_enforced(paths.root) else None
        if held is True:
            return False
        t = now()
        beat = _age(row["heartbeat_at"], t)
        if held is False:
            # nobody holds the lock: dead, unless the child was just launched and has not
            # reached its first heartbeat yet
            started = _age(row["started_at"], t)
            return not (beat is None and started is not None and started < grace)
        last = beat if beat is not None else _age(row["started_at"], t)
        return last is None or last > heartbeat_limit

    return is_stale


def recover_stale_runs(repo: Repo, paths: DataPaths) -> list[int]:
    """Clear the lock a dead run left: interrupted, files waiting again, half-imported
    snapshots discarded. Safe to call at any time; a live run is left alone."""
    is_stale = make_is_stale(paths)
    cleared = []
    for row in repo.running_sync_runs():
        if is_stale(row):
            repo.abort_run(int(row["run_id"]), "interrupted")
            cleared.append(int(row["run_id"]))
    return cleared


def active_run(repo: Repo, paths: DataPaths):
    """The running row of a live sync, after clearing any stale one; None when idle."""
    recover_stale_runs(repo, paths)
    rows = repo.running_sync_runs()
    return rows[0] if rows else None


# --- starting ------------------------------------------------------------------------------
COMMAND_ENV = "PORTFOLIO_SYNC_COMMAND"  # tests only: a JSON list, with {data_dir} and {run_id}


def child_command(paths: DataPaths, run_id: int) -> list[str]:
    override = os.environ.get(COMMAND_ENV)
    if override:
        import json

        return [
            a.replace("{data_dir}", str(paths.root)).replace("{run_id}", str(run_id))
            for a in json.loads(override)
        ]
    return [
        sys.executable, "-m", "portfolio_xray.cli", "sync",
        "--data-dir", str(paths.root), "--run-id", str(run_id),
    ]  # fmt: skip


def start_processing(
    paths: DataPaths,
    *,
    command: Callable[[DataPaths, int], list[str]] = child_command,
    env: dict[str, str] | None = None,
) -> StartResult:
    """Launch one background sync, or report the one already running. Returns at once."""
    paths.ensure()
    repo = Repo.open(paths.db)
    paths.tighten()
    try:
        run_id, created = repo.claim_sync_run(None, make_is_stale(paths))
        if not created:
            return StartResult(run_id, False)
        try:
            proc = _spawn(command(paths, run_id), paths, run_id, env)
        except Exception:
            repo.abort_run(run_id, "failed")
            raise
        repo.set_run_pid(run_id, proc.pid)
        threading.Thread(
            target=_reap, args=(proc, paths, run_id), daemon=True, name=f"reap-{run_id}"
        ).start()
        return StartResult(run_id, True)
    finally:
        repo.close()


def plain_reason(returncode: int, log_text: str) -> str:
    """One plain sentence for a child that ended badly. Never the log itself."""
    low = log_text.lower()
    if returncode == 4 or "already running" in low:
        return "Another sync was already running."
    if "config error" in low:
        return "The settings file could not be read. Check config/config.yaml in the data folder."
    if returncode < 0:
        return "The sync was stopped before it finished."
    return f"The sync stopped before it could start (exit code {returncode})."


def _reap(proc, paths: DataPaths, run_id: int) -> None:
    """When the child ends with an error while its run still says 'running', record the run as
    failed with a plain reason, so the page can say so at once."""
    rc = proc.wait()
    if rc <= 0:  # success, or killed by a signal: recovery handles a kill, never this thread
        return
    try:
        log = (paths.reports / f"sync-run-{run_id}.log").read_text(errors="replace")
    except OSError:
        log = ""
    repo = Repo.open(paths.db)
    try:
        row = repo.get_sync_run(run_id)
        if row is not None and row["status"] == "running":
            repo.abort_run(run_id, "failed", reason=plain_reason(rc, log))
    except Exception:  # the next start's recovery will clear it
        pass
    finally:
        repo.close()


def _spawn(cmd: list[str], paths: DataPaths, run_id: int, env: dict[str, str] | None):
    paths.reports.mkdir(parents=True, exist_ok=True)
    log = paths.reports / f"sync-run-{run_id}.log"  # the child's progress text; no amounts
    fd = os.open(
        log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600
    )  # owner-only, whatever the umask
    try:
        return subprocess.Popen(  # noqa: S603 - our own interpreter and module
            cmd,
            stdin=subprocess.DEVNULL, stdout=fd, stderr=fd,
            env={**os.environ, INBOX_ENV: str(paths.inbox), **(env or {})},
            start_new_session=True,  # survives the web app's own shutdown signals
            close_fds=True,
        )  # fmt: skip
    finally:
        os.close(fd)


# --- the child -------------------------------------------------------------------------------
def sync_process(
    data_dir: Path | str | None,
    run_id: int | None = None,
    *,
    make_ctx: Callable[[Path], object],
    wrap_sink: Callable[[object], object] | None = None,
    echo: Callable[[str], None] | None = None,
) -> dict:
    """Run one sync as this process. Holds the process lock for the whole run, so a second
    start finds it held. Raises `SyncBusy` when another sync holds it."""
    from .progress import DbSink, EchoSink, TeeSink
    from .sync import run_sync

    paths = DataPaths.for_root(data_dir)
    paths.ensure()
    lock = RunLock(lock_path(paths))
    if not lock.acquire():
        raise SyncBusy(run_id)
    try:
        ctx = make_ctx(paths.root)
        ctx.repo.reap_runs(keep_run_id=run_id)  # holding the lock proves any other run is dead
        if run_id is None:
            run_id = ctx.repo.start_sync_run(os.getpid())
        else:
            ctx.repo.set_run_pid(run_id, os.getpid())
        sinks = [DbSink(ctx.paths.db)] + ([EchoSink(echo)] if echo else [])
        sink = TeeSink(*sinks)
        if wrap_sink:
            sink = wrap_sink(sink)
        _terminate_as_interrupt()
        return run_sync(ctx, sink=sink, run_id=run_id)
    finally:
        lock.release()


def _terminate_as_interrupt() -> None:
    """A container stop sends SIGTERM: treat it as an interrupt so the run is marked
    interrupted and its files wait again, instead of dying with the row still 'running'."""
    if threading.current_thread() is not threading.main_thread():
        return

    def handler(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handler)
