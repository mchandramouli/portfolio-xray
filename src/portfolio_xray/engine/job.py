"""The sync as a background job inside the engine: a thread, never a child process.

One run at a time. `start()` returns the running one when there is one, and starts nothing. The
run's progress is a `MemorySink`; `GET /sync` reads it without touching the database. A stop
signal sets a flag the run checks after each position, so it ends as interrupted with its
snapshot still `building` (then discarded) and the views unchanged.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from ..progress import MemorySink
from ..sync import KEEP_BACKUPS, StopRequested, backup_database, run_sync

# Shown on the page and in the command line, so they name neither the page's button nor the
# command: the engine does not know which one is showing them.
FAIL_REASON = "The run stopped because of an error. Start it again to try again."
STOPPED_REASON = (
    "The run was stopped before it finished. The unfinished files are waiting; "
    "start it again to continue."
)
BUSY = "A run is in progress. Try again when it finishes."


class Busy(RuntimeError):
    """A run (or another long operation) is using the engine."""


class _Exclusive:
    def __init__(self, job):
        self.job = job

    def __enter__(self):
        self.job._mu.acquire()
        if self.job.running:
            self.job._mu.release()
            raise Busy(BUSY)
        return self

    def __exit__(self, *exc):
        self.job._mu.release()


@dataclass(frozen=True)
class Started:
    run_id: int
    started: bool


class SyncJob:
    def __init__(self, engine):
        self.engine = engine
        self.sink = MemorySink()
        self._mu = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_error_type: str | None = None

    # --- control ----------------------------------------------------------------------
    @property
    def running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    @property
    def busy(self) -> bool:
        """A run that has not yet reported it is over (its thread may still be finishing)."""
        return self.running and self.sink.status == "running"

    def start(self) -> Started:
        with self._mu:
            t = self._thread
            if (
                t is not None
                and t.is_alive()
                and self.sink.status in ("done", "failed", "interrupted")
            ):
                # the run has said it is over and is only writing its backup copy: a person who
                # presses Start the moment the page says "done" must not be told it is running
                t.join(10)
            if self.running:
                return Started(int(self.sink.run_id or 0), False)
            self._stop.clear()
            # Every run starts from what is on disk now: a classification, contact or key saved
            # since the engine started (or since the last run) is used, with no restart.
            self.engine.ctx = self.engine.build_ctx()
            with self.engine.db.write() as repo:
                run_id = repo.start_sync_run()
            self.sink = MemorySink()
            self.sink.run_id, self.sink.status = run_id, "running"
            self._thread = threading.Thread(
                target=self._run, args=(run_id, self.sink), name=f"sync-{run_id}", daemon=True
            )
            self._thread.start()
            return Started(run_id, True)

    def exclusive(self):
        """Hold the right to start a run while something else (an import, a rebuild) uses the
        classifier for a long time. Raises `Busy` when a run is going."""
        return _Exclusive(self)

    def stop(self, wait: float = 15.0) -> bool:
        """Ask the run to end at the next position and wait for it. True when it has ended."""
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(wait)
        return not self.running

    def join(self, timeout: float | None = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    def snapshot(self) -> dict[str, Any]:
        return self.sink.snapshot()

    # --- the thread -------------------------------------------------------------------
    def _run(self, run_id: int, sink: MemorySink) -> None:
        eng = self.engine
        ctx = eng.ctx
        try:
            report = run_sync(ctx, sink=sink, run_id=run_id, should_stop=self._stop.is_set)
            try:  # a copy of the database after each finished run; keeps the last three
                backup_database(ctx, keep=KEEP_BACKUPS, source=eng.db.reader())
            except Exception:  # a failed copy never fails the run
                sink.activity("The backup copy could not be written.")
            eng.paths.tighten()
            del report
        except StopRequested:
            sink.fail(STOPPED_REASON)
        except Exception as e:
            self.last_error_type = type(e).__name__  # the type only; never a value
            sink.fail(FAIL_REASON)
            if sink.status == "running":  # failed before the sink was told
                sink.run_finished("failed", {})
