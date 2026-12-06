"""One-shot sync: inbox -> import -> processed/failed -> refresh stale lookups -> run report.

`portfolio sync` and the web app's "Start importing" both run `run_sync`. Idempotent: a second
run with nothing new in the inbox changes nothing. A failed file never blocks the others.

Progress goes to a sink (see `SyncSink`); `NullSink` ignores it. The sink never receives amounts
or account details: only file names, step names, counts, tickers and identifiers.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from . import sources
from .classifying import reclassify_current
from .importer import FileReport, file_hash, import_file
from .models import Position
from .paths import DataPaths
from .progress import scrub
from .providers.symbols import normalize_symbol

MAX_EXAMPLES = 20
NEEDS_NAME = "needs an account name; name it in the web app"
HELD_DROP = "held for review: much smaller than the previous statement; confirm or discard it"
PARTIAL_SUFFIXES = (".part", ".crdownload", ".tmp", ".download")


class SyncSink(Protocol):
    """Where progress goes. Every method must be cheap and must never raise."""

    def run_started(self, run_id: int, files: list[InboxFile]) -> None: ...
    def file_status(self, name: str, status: str, step: str | None = None) -> None: ...
    def file_counts(self, name: str, done: int, total: int) -> None: ...
    def file_finished(self, name: str, status: str, detail: str | None) -> None: ...
    def stage(self, stage: str, done: int, total: int) -> None: ...
    def activity(self, text: str) -> None: ...
    def run_finished(self, status: str, report: dict[str, Any]) -> None: ...


class NullSink:
    def run_started(self, run_id, files): ...
    def file_status(self, name, status, step=None): ...
    def file_counts(self, name, done, total): ...
    def file_finished(self, name, status, detail): ...
    def stage(self, stage, done, total): ...
    def activity(self, text): ...
    def run_finished(self, status, report): ...


@dataclass(frozen=True)
class InboxFile:
    name: str
    path: Path
    size: int
    file_hash: str
    source_id: str | None  # detected brokerage plugin, None when none matches


def scan_inbox(paths: DataPaths) -> list[InboxFile]:
    """The files waiting in the inbox, by name. Reads and hashes; changes nothing."""
    out = []
    if not paths.inbox.is_dir():
        return out
    for p in sorted(paths.inbox.iterdir(), key=lambda x: x.name.lower()):
        if p.name.startswith(".") or not p.is_file() or p.name.lower().endswith(PARTIAL_SUFFIXES):
            continue
        try:
            digest, size = file_hash(p), p.stat().st_size
        except OSError:
            continue
        try:
            cls = sources.detect(p)
        except Exception:  # ambiguous or unreadable: the import reports it
            cls = None
        out.append(InboxFile(p.name, p, size, digest, cls.id if cls else None))
    return out


# --- files ----------------------------------------------------------------------------------
def _place(src: Path, dest_dir: Path, digest: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.exists():
        dest = dest_dir / f"{src.stem}-{digest[:8]}{src.suffix}"
    shutil.move(str(src), str(dest))
    os.utime(dest)  # the age of a processed file counts from now
    return dest


def apply_keep_processed(paths: DataPaths, keep: str, now: datetime | None = None) -> int:
    """`none` deletes everything in processed/, `90d` what is older than 90 days, `all` nothing.
    Failed files are never deleted. Returns files removed."""
    if keep == "all" or not paths.processed.is_dir():
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=90)
    n = 0
    for p in paths.processed.iterdir():
        if not p.is_file():
            continue
        if keep == "none" or datetime.fromtimestamp(p.stat().st_mtime, UTC) < cutoff:
            p.unlink()
            n += 1
    return n


# --- per-file events for the importer --------------------------------------------------------
class StopRequested(BaseException):
    """The engine was told to stop. Not an `Exception`: nothing in the pipeline swallows it."""


class FileEvents:
    """Turns the importer's callbacks into counts on the sink, and is where a stop is noticed:
    after each position's rows are complete the run checks `should_stop`, so a stop ends it at
    the next position with the snapshot still `building`, never half visible.

    Progress lives in the engine's memory, so nothing here commits: a file's snapshot is
    written in one transaction and becomes visible all at once."""

    COMMIT_EVERY = 250  # positions between commits; each commit lets a waiting save in

    def __init__(self, sink: SyncSink, name: str, should_stop=None, repo=None):
        self.sink, self.name, self.should_stop, self.repo = sink, name, should_stop, repo
        self.done = self.total = 0

    def parsed(self, positions: int) -> None:
        self.total, self.done = positions, 0
        self.sink.file_status(self.name, "working", "classifying")
        self.sink.file_counts(self.name, 0, positions)

    def check(self) -> None:
        """Raise `StopRequested` when a stop was asked for. Called between a file's steps."""
        if self.should_stop is not None and self.should_stop():
            raise StopRequested

    def position(self) -> None:
        self.done += 1
        self.sink.file_counts(self.name, self.done, self.total)
        self.check()
        if self.repo is not None and self.done % self.COMMIT_EVERY == 0:
            # The snapshot is `building`, so nothing reads it yet: committing the rows so far
            # costs nothing in consistency. It ends the write transaction, which releases the
            # engine's write lock, so a save from the page waits for 250 positions at most,
            # not for the whole file. A kill leaves a `building` snapshot that start-up
            # recovery deletes, as before.
            self.repo.commit()


@dataclass
class FileOutcome:
    name: str
    status: str  # done | held | failed
    detail: str = ""
    snapshot_ids: list[int] = field(default_factory=list)
    imported: FileReport | None = None


def _outcome(rep: FileReport) -> tuple[str, str]:
    snaps = rep.snapshots
    if rep.status == "failed":
        return "failed", rep.detail
    if rep.status == "waiting_review":
        return "held", NEEDS_NAME
    if rep.status == "skipped":
        return "done", "already imported"
    bad = [s for s in snaps if s["status"] in ("failed", "rejected")]
    if snaps and len(bad) == len(snaps):
        return "failed", scrub("; ".join(str(s.get("detail", "")) for s in bad))[:300]
    if any(s["status"] == "held" for s in snaps):
        return "held", HELD_DROP  # the amounts stay in the review item, never in progress text
    closed = [s["detail"] for s in snaps if s.get("closed")]
    return "done", " ".join(closed)  # a closed account's statement is read and left unimported


# --- the run ---------------------------------------------------------------------------------
def run_sync(
    ctx, *, sink: SyncSink | None = None, run_id: int | None = None, should_stop=None
) -> dict[str, Any]:
    """Process every file in the inbox, refresh stale lookups, write the report. Returns it."""
    sink = sink or NullSink()
    repo, paths, clf = ctx.repo, ctx.paths, ctx.classifier
    run_id = run_id or repo.start_sync_run()
    started = datetime.now(UTC)
    review_mark = repo.max_review_item_id()
    counts_before = request_totals(ctx)
    outcomes: list[FileOutcome] = []
    try:
        files = scan_inbox(paths)
        sink.run_started(run_id, files)
        _attach(clf, sink)
        for f in files:
            if should_stop is not None and should_stop():
                raise StopRequested
            outcomes.append(_process_file(ctx, f, sink, run_id, should_stop))
        if should_stop is not None and should_stop():
            raise StopRequested
        refreshed = _refresh_stale(ctx, sink)
        removed = apply_keep_processed(paths, ctx.accounts.config.keep_processed)
        if should_stop is not None and should_stop():
            raise StopRequested  # a stop before the report
        report = _report(ctx, run_id, started, outcomes, refreshed, removed, review_mark)
        report["requests"] = request_report(ctx, counts_before)
        status = "done"
    except BaseException as e:
        repo.rollback()
        status = "failed" if isinstance(e, Exception) else "interrupted"
        sink.run_finished(status, {})
        repo.abort_run(run_id, status)  # no half-built snapshot stays
        raise
    finally:
        _detach(clf)
    path = _write_report(paths, run_id, started, report)
    paths.tighten()
    report["report_file"] = path.name
    repo.finish_sync_run(run_id, status, json.dumps(report))
    sink.run_finished(status, report)
    return report


def _attach(clf, sink: SyncSink) -> None:
    clf.progress = sink.stage
    clf.activity = sink.activity
    if clf.lookthrough is not None:
        clf.lookthrough.progress = sink.stage
        clf.lookthrough.activity = sink.activity
    if hasattr(clf.provider, "activity"):
        clf.provider.activity = sink.activity
    if clf.figi is not None:
        clf.figi.activity = sink.activity


def _detach(clf) -> None:
    clf.progress = clf.activity = None
    if clf.lookthrough is not None:
        clf.lookthrough.progress = clf.lookthrough.activity = None
    if hasattr(clf.provider, "activity"):
        clf.provider.activity = None
    if clf.figi is not None:
        clf.figi.activity = None
    if clf.lookthrough is not None:
        clf.lookthrough.nport.activity = None


def _process_file(ctx, f: InboxFile, sink: SyncSink, run_id: int, should_stop=None) -> FileOutcome:
    repo, paths = ctx.repo, ctx.paths
    sink.file_status(f.name, "working", "reading")
    events = FileEvents(sink, f.name, should_stop, repo)
    try:
        rep = import_file(
            repo, ctx.accounts, ctx.classifier, f.path, run_id=run_id, events=events,
            account_name=repo.get_file_account_name(f.file_hash),
        )  # fmt: skip
        status, detail = _outcome(rep)
    except Exception as e:  # one bad file never stops the run
        repo.rollback()
        detail = f"{type(e).__name__} while importing"
        repo.upsert_import_file(f.file_hash, f.name, f.source_id, "failed", detail)
        repo.add_review_item("failed_file", {"file": f.name, "reason": detail})
        rep, status = FileReport(f.name, "failed", detail), "failed"
    out = FileOutcome(
        f.name, status, detail, [s["snapshot_id"] for s in rep.snapshots if "snapshot_id" in s], rep
    )
    events.check()  # a stop before the file is moved: it stays in the inbox, waiting
    if status == "failed":
        _place(f.path, paths.failed, f.file_hash)
    elif status == "done":
        if ctx.accounts.config.keep_processed == "none":
            f.path.unlink(missing_ok=True)
        else:
            _place(f.path, paths.processed, f.file_hash)
    # a file that needs an account name stays in the inbox and is listed on every run; a file
    # whose snapshot was held for a sharp drop is finished: the review item carries it
    if status == "held" and detail != NEEDS_NAME:
        _place(f.path, paths.processed, f.file_hash)
    if events.total and status == "done":
        sink.file_counts(f.name, events.total, events.total)
    sink.file_finished(f.name, status, detail or None)
    return out


def _refresh_stale(ctx, sink: SyncSink) -> dict[str, int]:
    """Ask again for what the cache holds past `lookup_max_age_days`, for the symbols currently
    held. A refresh that cannot be done leaves the stored data in use and unstamped (the next
    run tries again); `freshness` counts it. Returns what was attempted."""
    repo, clf = ctx.repo, ctx.classifier
    provider = clf.provider
    fresh = getattr(provider, "freshness", None)
    out = {"funds": 0, "securities": 0, "filings": 0}
    if fresh is None:
        return out
    cutoff = fresh.cutoff()
    tickers = sorted({t for s in repo.held_symbols() if (t := normalize_symbol(s, clf.aliases))})
    funds, secs = repo.stale_provider_tickers(cutoff, tickers)
    # a held symbol whose lookup failed with nothing stored is asked for again (and once it is
    # answered the positions are reclassified below)
    repaired = 0
    for t in repo.unanswered_provider_tickers(tickers):
        if fresh.host_down(provider.HOST):
            break
        sink.activity(f"Looking up ticker {t} again...")
        getattr(provider, "retry", lambda _t: None)(t)  # once more, at the end of the run
        if provider.fund(t) is None:
            provider.security(t)
        if not fresh.lookup_missing(t):
            repaired += 1
    for t in funds:
        if fresh.host_down(provider.HOST):  # out after three failures in a row
            break
        sink.activity(f"Refreshing fund data for {t}...")
        provider.fund(t)
        out["funds"] += 1
    for t in secs:
        if fresh.host_down(provider.HOST):
            break
        sink.activity(f"Refreshing ticker {t}...")
        provider.security(t)
        out["securities"] += 1
    if clf.lookthrough is not None:
        nport = clf.lookthrough.nport
        # a fund the classifier keeps whole is never looked through, so its filing is not asked
        # for (nor refreshed); filings already stored for it stay as they are
        fund_tickers = _tickers_to_look_through(repo, clf, tickers)
        for series, cik in repo.stale_filing_series(cutoff, fund_tickers):
            if fresh.host_down(nport.SEC):
                break
            sink.activity(f"Checking for new holdings of fund series {series}...")
            try:
                nport.refresh(series, cik)
                out["filings"] += 1
            except Exception:  # counted by freshness; the stored filing stays in use
                continue
        # a held fund with an SEC series and no stored filing: asked for again (one request a run;
        # a fund SEC has no filing for costs one request per run). A filing that arrives
        # means the positions are reclassified below.
        for series, cik in repo.funds_without_filing(fund_tickers):
            if fresh.host_down(nport.SEC):
                break
            if series in nport.no_filing or nport._marked(series):  # SEC said none, recently
                continue
            sink.activity(f"Looking for holdings of fund series {series}...")
            try:
                nport.ensure(series, cik)
                out["filings"] += 1
            except Exception:  # none at SEC, or the host failed: counted by freshness
                continue
    if any(out.values()) or repaired:  # anything refreshed counts, even if another refresh failed
        sink.activity("Applying refreshed data...")
        if clf.lookthrough is not None:
            clf.lookthrough.forget_expansions()  # a fund first found "no filing" is looked at again
        reclassify_current(repo, clf)
    return out


REQUEST_HOSTS = ("sec.gov", "api.openfigi.com", "data_provider")


def request_totals(ctx) -> dict[str, dict]:
    """What has been sent so far, by host. The SEC and OpenFIGI go through one HTTP client; the
    data provider has its own count (one per lookup made)."""
    from .http import RequestCounts

    clf = ctx.classifier
    http = getattr(getattr(clf, "lookthrough", None), "nport", None)
    client = getattr(http, "http", None)
    total = dict(client.counts.take()) if hasattr(client, "counts") else {}
    inner = getattr(getattr(clf, "provider", None), "inner", None)
    if hasattr(inner, "counts"):
        total["data_provider"] = inner.counts.take().get(inner.HOST, {})
    return RequestCounts.take_all(total)


def request_report(ctx, before: dict) -> dict[str, dict]:
    """This run's requests per host, counts only: sent, and failed split 429, 5xx, timeout,
    other. No URL, ticker or amount."""
    from .http import RequestCounts

    return RequestCounts.since(request_totals(ctx), before, REQUEST_HOSTS)


def _tickers_to_look_through(repo, clf, tickers: list[str]) -> list[str]:
    """`tickers` minus those every held position of which the classifier keeps whole. A ticker
    that any position would look through stays; so does one with no stored class yet."""
    kept: dict[str, bool] = {}
    for r in repo.held_position_rows():
        t = normalize_symbol(r["symbol"], clf.aliases)
        if not t:
            continue
        p = Position(
            description=r["description"], market_value=None, symbol=r["symbol"],
            cusip=r["cusip"], security_type=r["security_type"], flag=r["flag"],
        )  # fmt: skip
        kept[t] = kept.get(t, True) and clf.keeps_whole(p)
    return [t for t in tickers if not kept.get(t, False)]


def _report(ctx, run_id, started, outcomes, refreshed, removed, review_mark) -> dict[str, Any]:
    repo = ctx.repo
    accounts, all_ids = [], []
    for o in outcomes:
        if not o.imported:
            continue
        for s in o.imported.snapshots:
            if "snapshot_id" not in s:
                continue
            all_ids.append(s["snapshot_id"])
            snap = repo.get_snapshot(s["snapshot_id"])
            prev = (
                repo.previous_snapshot(snap["account_key"], snap["statement_date"])
                if snap
                else None
            )
            before = repo.snapshot_stats(prev["snapshot_id"])[1] if prev else None
            accounts.append(
                {
                    "account": s["account"], "file": o.name, "statement_date": s["date"],
                    "status": s["status"], "positions": s["positions"],
                    "total_cents": s["total_cents"], "previous_cents": before,
                    "change_cents": None if before is None else s["total_cents"] - before,
                    "unclassified": s["unclassified"],
                }
            )  # fmt: skip
    new = repo.new_security_ids(all_ids)
    kinds: dict[str, int] = {}
    for it in repo.review_items_after(review_mark):
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    return {
        "run_id": run_id,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": "done",
        "files": [{"name": o.name, "status": o.status, "detail": o.detail} for o in outcomes],
        "accounts": accounts,
        "value_change_cents": sum(a["change_cents"] or 0 for a in accounts),
        "new_securities": {"count": len(new), "examples": [n or i for i, n in new[:MAX_EXAMPLES]]},
        "new_review_items": kinds,
        "open_review_items": len(repo.list_review_items("open")),
        "refreshed": refreshed,
        "refresh_failures": _failures(ctx),
        "processed_files_removed": removed,
    }


def _failures(ctx) -> dict[str, Any]:
    fresh = getattr(ctx.classifier.provider, "freshness", None)
    if fresh is None:
        return {"failed": 0, "funds": 0, "stocks": 0, "missing": 0, "hosts": [],
                "oldest_used": None, "line": None}  # fmt: skip
    repo = ctx.repo

    def series_of(ticker: str) -> str | None:
        row = repo.get_fund(ticker.upper())
        return row["series_id"] if row else None

    held = {t for s in repo.held_symbols() if (t := normalize_symbol(s, ctx.classifier.aliases))}
    held_series = {sid for t in held if (sid := series_of(t))}

    def is_held(key: str) -> bool:
        """`key` is a series ID or, for a fund with no SEC series, its ticker."""
        return key in held_series or key in held

    return fresh.report(series_of, is_held)


def _write_report(paths: DataPaths, run_id: int, started: datetime, report: dict) -> Path:
    paths.reports.mkdir(parents=True, exist_ok=True)
    path = paths.reports / f"sync-{started:%Y%m%d-%H%M%S}-{run_id}.json"
    path.write_text(json.dumps(report, indent=1))
    return path


# --- backup ----------------------------------------------------------------------------------
KEEP_BACKUPS = 3


def backup_database(ctx, keep: int | None = None, source=None) -> Path:
    """A dated copy of the database in backups/. A second one the same day is kept too. With
    `keep`, older copies beyond the newest `keep` are removed."""
    paths = ctx.paths
    paths.backups.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC)
    dest = paths.backups / f"portfolio-{stamp:%Y-%m-%d-%H%M%S-%f}.db"
    if source is not None:  # a read connection: the last committed state, no waiting
        from .db.repo import backup_connection

        backup_connection(source, dest)
    else:
        ctx.repo.backup_to(dest)
    dest.chmod(0o600)
    if keep:
        copies = sorted(paths.backups.glob("portfolio-*.db"), key=lambda p: p.name)
        for old in copies[:-keep]:
            old.unlink(missing_ok=True)
    return dest
