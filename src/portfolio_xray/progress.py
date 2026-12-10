"""Progress of a sync, written to the database for the web app to read.

`DbSink` implements `sync.SyncSink`. It uses its own connection with a very short lock wait, so
it can never stall the sync: when the database is busy it keeps the update in memory and writes
it at the next chance. Final states (a file done, the run finished) are retried until they land.

What is written, and nothing else: file names (long digit runs masked), step names, counts, an
estimate in seconds, and activity lines made of tickers, series ids and counts. Never an amount,
an account number or a contact.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .db.connection import connect

MAX_LINE = 200
KEEP_LINES = 200  # activity rows kept per run
MIN_WRITE_GAP = 0.4  # seconds between routine writes
HEARTBEAT_EVERY = 1.0  # also the longest a throttled update waits while the engine is busy
SLOW_MIN_TOTAL = 20  # a step shows an estimate only when it has this many items
_LONG_DIGITS = re.compile(r"\d{7,}")
_AMOUNT = re.compile(r"[$]?\d[\d,]*\.\d+")


def mask_name(name: str) -> str:
    """Hide all but the last four digits of any run of 7 or more digits (account numbers)."""
    return _LONG_DIGITS.sub(lambda m: "•" * (len(m.group()) - 4) + m.group()[-4:], name)


def scrub(text: str) -> str:
    """Remove anything shaped like an amount (digits, a point, digits) from progress text."""
    return _AMOUNT.sub("[amount]", text)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def friendly(stage: str, total: int) -> str:
    """Plain wording for a slow step. `stage` is a label made by the engine: tickers and ids."""
    if stage.startswith("reference set "):
        return f"Building the size and style lists from {stage.removeprefix('reference set ')}"
    if stage.endswith(" identifiers"):
        return (
            f"Looking up {total:,} identifiers for fund series {stage.removesuffix(' identifiers')}"
        )
    if stage == "sector data":
        return f"Looking up sector data for {total:,} securities"
    return f"{stage}: {total:,} to do"


def eta_text(seconds: float) -> str:
    if seconds < 60:
        return "less than a minute left"
    m = round(seconds / 60)
    return f"about {m} minute{'s' if m != 1 else ''} left"


class DbSink:
    def __init__(
        self,
        db_path: Path | str,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        lock_wait: float = 0.02,
        min_gap: float = MIN_WRITE_GAP,
    ):
        self._conn = connect(db_path, shared=True)  # every use is under self._mu
        self._conn.execute(f"PRAGMA busy_timeout = {int(lock_wait * 1000)}")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._clock, self._sleep, self._min_gap = clock, sleep, min_gap
        self._mu = threading.RLock()
        self.run_id: int | None = None
        self._files: dict[str, dict] = {}  # name -> row state
        self._dirty_files: set[str] = set()
        self._lines: list[tuple[str, str]] = []  # (at, text) not yet written
        self._run: dict = {}  # stage, stage_done, stage_total, eta_seconds
        self._run_dirty = False
        self._last_write = 0.0
        self._current: str | None = None  # the file being processed
        self._stage_label: str | None = None
        self._stage_start = 0.0
        self._last_eta_line = (0.0, "")
        self._stop_beat = threading.Event()
        self._beat: threading.Thread | None = None

    # --- SyncSink ---------------------------------------------------------------------
    def run_started(self, run_id: int, files) -> None:
        with self._mu:
            self.run_id = run_id
            for i, f in enumerate(files):
                self._files[f.name] = {
                    "position": i, "file_hash": f.file_hash, "name": mask_name(f.name),
                    "size_bytes": f.size, "source_id": f.source_id, "status": "waiting",
                    "step": None, "done": 0, "total": 0, "detail": None,
                }  # fmt: skip
                self._dirty_files.add(f.name)
            self._write(final=True, insert_files=True)
        self._start_heartbeat()

    def file_status(self, name: str, status: str, step: str | None = None) -> None:
        with self._mu:
            row = self._files.get(name)
            if row is None:
                return
            row.update(status=status, step=step)
            if status == "working":
                self._current = name
            self._dirty_files.add(name)
            self._write(urgent=True)  # a change of state is rare: never throttled

    def file_counts(self, name: str, done: int, total: int) -> None:
        with self._mu:
            row = self._files.get(name)
            if row is None:
                return
            row.update(done=done, total=total)
            self._dirty_files.add(name)
            self._write()

    def file_finished(self, name: str, status: str, detail: str | None) -> None:
        with self._mu:
            row = self._files.get(name)
            if row is None:
                return
            row.update(status=status, step=None, detail=(detail or None) and scrub(detail)[:300])
            if status == "done" and row["total"]:
                row["done"] = row["total"]
            self._dirty_files.add(name)
            if self._current == name:
                self._current = None
            self._write(final=True)

    def stage(self, stage: str, done: int, total: int) -> None:
        with self._mu:
            now = self._clock()
            if stage != self._stage_label:
                self._stage_label, self._stage_start = stage, now
                self._last_eta_line = (0.0, "")
                if total:
                    self._say(friendly(stage, total))
            eta = None
            if total >= SLOW_MIN_TOTAL and 0 < done < total and now - self._stage_start >= 2.0:
                eta = int((now - self._stage_start) / done * (total - done))
                self._maybe_eta_line(stage, total, eta, now)
            finished = total > 0 and done >= total
            self._run.update(
                stage=None if finished else stage, stage_done=None if finished else done,
                stage_total=None if finished else total, eta_seconds=eta,
            )  # fmt: skip
            if finished:
                self._stage_label = None
            self._run_dirty = True
            self._set_current_step("classifying" if finished else "looking up funds")
            self._write(final=finished)

    def activity(self, text: str) -> None:
        with self._mu:
            self._say(text)
            self._write()

    def run_finished(self, status: str, report) -> None:
        self._stop_heartbeat()
        with self._mu:
            self._run.update(stage=None, stage_done=None, stage_total=None, eta_seconds=None)
            self._run_dirty = True
            if status != "done":
                for name, row in self._files.items():
                    if row["status"] in ("waiting", "working"):  # not finished: waiting again
                        row.update(
                            status="waiting", step=None, done=0,
                            detail="run interrupted" if status == "interrupted" else "run stopped",
                        )  # fmt: skip
                        self._dirty_files.add(name)
            self._write(final=True)
            self._conn.close()

    # --- helpers ----------------------------------------------------------------------
    def _set_current_step(self, step: str) -> None:
        name = self._current
        if name and self._files[name]["status"] == "working":
            self._files[name]["step"] = step
            self._dirty_files.add(name)

    def _say(self, text: str) -> None:
        if self._lines and self._lines[-1][1] == scrub(" ".join(text.split()))[:MAX_LINE]:
            return  # the same line twice in a row adds nothing
        self._lines.append((_now(), scrub(" ".join(text.split()))[:MAX_LINE]))

    def _maybe_eta_line(self, stage: str, total: int, eta: int, now: float) -> None:
        text = f"{friendly(stage, total)} ({eta_text(eta)})"
        last_at, last_text = self._last_eta_line
        if text != last_text and now - last_at >= 15.0:
            self._say(text)
            self._last_eta_line = (now, text)

    # --- writing ----------------------------------------------------------------------
    def _write(self, final: bool = False, insert_files: bool = False, urgent: bool = False) -> bool:
        """Write what is pending. A routine call is skipped when it came too soon or the
        database is busy; an urgent one skips only the timing check; a final one retries for
        up to 10 seconds."""
        if self.run_id is None:
            return False
        now = self._clock()
        if not (final or urgent) and now - self._last_write < self._min_gap:
            return False
        deadline = now + (10.0 if final else 0.0)
        while True:
            try:
                self._flush(insert_files)
                self._last_write = self._clock()
                return True
            except sqlite3.OperationalError:
                self._conn.rollback()
                if self._clock() >= deadline:
                    return False
                self._sleep(0.1)

    def _flush(self, insert_files: bool) -> None:
        c, rid = self._conn, self.run_id
        if insert_files:
            c.executemany(
                "INSERT OR REPLACE INTO sync_files (run_id, position, file_hash, name, size_bytes, "
                "source_id, status, step, done, total, detail, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (rid, r["position"], r["file_hash"], r["name"], r["size_bytes"], r["source_id"],
                     r["status"], r["step"], r["done"], r["total"], r["detail"], _now())
                    for n, r in self._files.items() if n in self._dirty_files
                ],
            )  # fmt: skip
        else:
            for n in self._dirty_files:
                r = self._files[n]
                c.execute(
                    "UPDATE sync_files SET status=?, step=?, done=?, total=?, detail=?, "
                    "updated_at=? WHERE run_id=? AND position=?",
                    (r["status"], r["step"], r["done"], r["total"], r["detail"], _now(), rid,
                     r["position"]),
                )  # fmt: skip
        if self._lines:
            c.executemany(
                "INSERT INTO sync_activity (run_id, at, text) VALUES (?,?,?)",
                [(rid, at, t) for at, t in self._lines],
            )
            c.execute(
                "DELETE FROM sync_activity WHERE run_id = ? AND activity_id <= "
                "(SELECT MAX(activity_id) FROM sync_activity WHERE run_id = ?) - ?",
                (rid, rid, KEEP_LINES),
            )
        sets, args = ["heartbeat_at = ?"], [_now()]
        if self._run_dirty or self._run:
            for k in ("stage", "stage_done", "stage_total", "eta_seconds"):
                sets.append(f"{k} = ?")
                args.append(self._run.get(k))
        c.execute(f"UPDATE sync_runs SET {', '.join(sets)} WHERE run_id = ?", (*args, rid))  # noqa: S608
        c.commit()
        self._dirty_files.clear()
        self._lines.clear()
        self._run_dirty = False

    # --- heartbeat --------------------------------------------------------------------
    def _start_heartbeat(self) -> None:
        def beat() -> None:
            while not self._stop_beat.wait(HEARTBEAT_EVERY):
                with self._mu:
                    self._write(final=False)
                    try:
                        self._conn.execute(
                            "UPDATE sync_runs SET heartbeat_at = ? WHERE run_id = ?",
                            (_now(), self.run_id),
                        )
                        self._conn.commit()
                    except sqlite3.Error:
                        self._conn.rollback()

        self._beat = threading.Thread(target=beat, name="sync-heartbeat", daemon=True)
        self._beat.start()

    def _stop_heartbeat(self) -> None:
        self._stop_beat.set()
        if self._beat:
            self._beat.join(timeout=2)


class TeeSink:
    """Send every event to several sinks; one failing never stops the others or the sync."""

    def __init__(self, *sinks):
        self.sinks = sinks

    def __getattr__(self, name):
        def call(*a, **k):
            for s in self.sinks:
                try:
                    getattr(s, name)(*a, **k)
                except Exception:
                    continue

        return call


class EchoSink:
    """Plain-text progress on stderr for `portfolio sync` in a terminal."""

    def __init__(self, echo: Callable[[str], None]):
        self.echo = echo

    def run_started(self, run_id, files):
        self.echo(f"sync run {run_id}: {len(files)} file(s) waiting")

    def file_status(self, name, status, step=None):
        self.echo(f"  {mask_name(name)}: {step or status}")

    def file_counts(self, name, done, total): ...

    def file_finished(self, name, status, detail):
        self.echo(f"  {mask_name(name)}: {status}" + (f" ({scrub(detail)})" if detail else ""))

    def stage(self, stage, done, total):
        self.echo(f"    {scrub(stage)}: {done}/{total}")

    def activity(self, text):
        self.echo(f"  {scrub(text)}")

    def run_finished(self, status, report): ...
