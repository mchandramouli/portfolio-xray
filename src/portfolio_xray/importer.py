"""The one import path: file -> statements -> snapshots -> exposures. `sync` will wrap this."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import review, snapshots, sources
from .accounts import Accounts, NeedsName, SourceConflict
from .classify.precedence import Classifier
from .db.repo import Repo
from .exposure import build_snapshot


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@dataclass
class FileReport:
    path: str
    status: str  # imported | skipped | failed | waiting_review
    detail: str = ""
    snapshots: list[dict] = field(default_factory=list)


def import_file(
    repo: Repo,
    accounts: Accounts,
    classifier: Classifier,
    path: Path,
    *,
    as_of: date | None = None,
    account_name: str | None = None,
    force: bool = False,
    run_id: int | None = None,
    events=None,
) -> FileReport:
    path = Path(path)
    name = path.name
    try:
        digest = file_hash(path)
    except OSError as e:
        return FileReport(name, "failed", f"unreadable: {e.strerror}")
    prior = repo.get_import_file(digest)
    if prior and prior["status"] == "processed" and not force:
        return FileReport(name, "skipped", "same content already imported")

    try:
        cls = sources.detect(path)
    except sources.AmbiguousFormat as e:
        return _fail(repo, digest, name, None, str(e))
    if cls is None:
        return _fail(repo, digest, name, None, "no plugin recognises this layout")
    try:
        statements = cls(path).fetch()
    except Exception as e:  # a parse error fails this file only
        return _fail(repo, digest, name, cls.id, f"parse error: {type(e).__name__}: {e}")
    if not statements:
        return _fail(repo, digest, name, cls.id, "file contains no accounts")

    # "importing" until every account is written: a run that dies here leaves the file to be
    # imported again, not skipped as "already processed"
    repo.upsert_import_file(digest, name, cls.id, "importing", None)
    if events:
        events.parsed(sum(len(s.positions) for s in statements))
    mtime = datetime.fromtimestamp(path.stat().st_mtime).date()
    report = FileReport(name, "imported", f"format: {cls.id}")
    waiting = 0
    for st in statements:
        try:
            acct = accounts.resolve(st, user_name=account_name, file_hash=digest)
        except NeedsName as e:
            waiting += 1
            report.snapshots.append({"account": None, "status": "waiting", "detail": str(e)})
            continue
        except SourceConflict as e:
            report.snapshots.append({"account": None, "status": "rejected", "detail": str(e)})
            continue
        if acct.closed:
            report.snapshots.append(
                {
                    "account": acct.label, "status": "ignored", "closed": True,
                    "detail": closed_message(acct.label),
                }
            )  # fmt: skip
            continue
        if acct.ignored:
            report.snapshots.append(
                {"account": acct.label, "status": "ignored", "detail": "marked duplicate"}
            )
            continue
        res = None
        try:
            screened = review.screen(st)
            res = snapshots.write_snapshot(
                repo, acct.account_key, st, list(screened.positions), accounts.config,
                as_of=as_of, mtime=mtime, file_hash=digest, run_id=run_id,
                incomplete=screened.incomplete,
                defer=True,
            )  # fmt: skip
            review.queue_rows(repo, res.snapshot_id, res.position_ids, screened.positions)
            built = build_snapshot(
                repo,
                res.snapshot_id,
                classifier,
                res.statement_date,
                on_position=events.position if events else None,
                check=events.check if events else None,
            )
            for n, (pid, reason) in enumerate(built.unclassified):
                if events and n % 200 == 0:
                    events.check()  # a stop while the review items are written
                repo.add_review_item(
                    "unclassified", {"snapshot": res.snapshot_id, "position": pid, "reason": reason}
                )
            if events:
                events.check()  # a stop before the snapshot becomes visible
            snapshots.finalize(repo, res)  # visible only now, replacing any same-date snapshot
        except Exception as e:
            repo.rollback()
            if res is not None:
                repo.delete_snapshot(res.snapshot_id)  # never leave a half-built snapshot
            report.snapshots.append(
                {"account": acct.label, "status": "failed", "detail": f"{type(e).__name__}: {e}"}
            )
            continue
        count, total = repo.snapshot_stats(res.snapshot_id)
        report.snapshots.append(
            {
                "account": acct.label,
                "snapshot_id": res.snapshot_id,
                "status": res.status,
                "date": res.statement_date.isoformat(),
                "date_source": res.date_source,
                "positions": count,
                "total_cents": total,
                "replaced": res.replaced,
                "note": res.note,
                "reasons": list(screened.reasons),
                "cash_included": st.cash_included,
                "unclassified": len(built.unclassified),
            }
        )
    if waiting:
        repo.upsert_import_file(digest, name, cls.id, "waiting_review", "account needs a name")
        report.status = "waiting_review"
        report.detail = f"{waiting} account(s) need a name (use --account-name)"
    else:
        repo.upsert_import_file(digest, name, cls.id, "processed", None)
        repo.close_unnamed_items_for(digest)  # this file is imported: its own item is done
    accounts.find_identical_positions()
    return report


def closed_message(label: str) -> str:
    return f"{label} is closed, so this statement was not imported."


def _fail(repo: Repo, digest: str, name: str, source_id: str | None, why: str) -> FileReport:
    repo.upsert_import_file(digest, name, source_id, "failed", why)
    repo.add_review_item("failed_file", {"file": name, "reason": why})
    return FileReport(name, "failed", why)
