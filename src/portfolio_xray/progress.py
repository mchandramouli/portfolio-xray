"""Progress of a sync, kept in the engine's memory and served by its API.

`MemorySink` implements `sync.SyncSink`. It touches no database, so it can never stall the sync
or be stalled by it, and `snapshot()` answers at once. Lost on restart, which is fine: the inbox
is listed again.

What it holds, and nothing else: file names (long digit runs masked), step names, counts, an
estimate in seconds, and activity lines made of tickers, series ids and counts. Never an amount,
an account number or a contact.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime

MAX_LINE = 200
KEEP_LINES = 200  # activity lines kept per run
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


class MemorySink:
    """Progress of one run, in memory. Every method is cheap, takes a lock for a few
    assignments and never raises."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._mu = threading.Lock()
        self.run_id: int | None = None
        self.status = "idle"  # idle | running | done | failed | interrupted
        self.started_at: str | None = None
        self.reason: str | None = None
        self.summary: dict | None = None
        self._files: list[dict] = []
        self._by_name: dict[str, dict] = {}
        self._lines: deque[dict] = deque(maxlen=KEEP_LINES)
        self._seq = 0
        self._stage: dict | None = None
        self._stage_label: str | None = None
        self._stage_start = 0.0
        self._last_eta_line = (0.0, "")
        self._current: str | None = None

    # --- SyncSink ---------------------------------------------------------------------
    def run_started(self, run_id: int, files) -> None:
        with self._mu:
            self.run_id, self.status, self.started_at = run_id, "running", _now()
            self.reason = self.summary = None
            self._files = [
                {
                    "name": mask_name(f.name), "size_bytes": f.size, "source_id": f.source_id,
                    "status": "waiting", "step": None, "done": 0, "total": 0, "detail": None,
                }
                for f in files
            ]  # fmt: skip
            self._by_name = {f.name: row for f, row in zip(files, self._files, strict=True)}
            self._lines.clear()
            self._stage = self._stage_label = self._current = None

    def file_status(self, name: str, status: str, step: str | None = None) -> None:
        with self._mu:
            row = self._by_name.get(name)
            if row is None:
                return
            row.update(status=status, step=step)
            if status == "working":
                self._current = name

    def file_counts(self, name: str, done: int, total: int) -> None:
        with self._mu:
            row = self._by_name.get(name)
            if row is not None:
                row.update(done=done, total=total)

    def file_finished(self, name: str, status: str, detail: str | None) -> None:
        with self._mu:
            row = self._by_name.get(name)
            if row is None:
                return
            row.update(status=status, step=None, detail=scrub(detail)[:300] if detail else None)
            if status == "done" and row["total"]:
                row["done"] = row["total"]
            if self._current == name:
                self._current = None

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
            self._stage = (
                None
                if finished
                else {
                    "label": stage, "text": friendly(stage, total), "done": done, "total": total,
                    "eta_seconds": eta,
                    "eta_text": eta_text(eta) if eta is not None else None,
                }
            )  # fmt: skip
            if finished:
                self._stage_label = None
            if self._current and self._by_name[self._current]["status"] == "working":
                self._by_name[self._current]["step"] = (
                    "classifying" if finished else "looking up funds"
                )

    def activity(self, text: str) -> None:
        with self._mu:
            self._say(text)

    def run_finished(self, status: str, report) -> None:
        with self._mu:
            self._stage = None
            self.status = status
            if status == "done":
                self.summary = report or None
            if status != "done":
                for row in self._files:
                    if row["status"] in ("waiting", "working"):  # not finished: waiting again
                        row.update(status="waiting", step=None, done=0)

    # --- the engine -------------------------------------------------------------------
    def fail(self, reason: str) -> None:
        with self._mu:
            self.reason = reason

    def snapshot(self, last: int = 20) -> dict:
        """What the page shows. A copy: the caller cannot disturb the run."""
        with self._mu:
            return {
                "run_id": self.run_id, "status": self.status, "started_at": self.started_at,
                "files": [dict(f) for f in self._files],
                "stage": dict(self._stage) if self._stage else None,
                "activity": [ln["text"] for ln in list(self._lines)[-last:]],
                "reason": self.reason, "summary": self.summary,
            }  # fmt: skip

    # --- helpers ----------------------------------------------------------------------
    def _say(self, text: str) -> None:
        line = scrub(" ".join(text.split()))[:MAX_LINE]
        if self._lines and self._lines[-1]["text"] == line:
            return  # the same line twice in a row adds nothing
        self._seq += 1
        self._lines.append({"seq": self._seq, "text": line})

    def _maybe_eta_line(self, stage: str, total: int, eta: int, now: float) -> None:
        text = f"{friendly(stage, total)} ({eta_text(eta)})"
        last_at, last_text = self._last_eta_line
        if text != last_text and now - last_at >= 15.0:
            self._say(text)
            self._last_eta_line = (now, text)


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
