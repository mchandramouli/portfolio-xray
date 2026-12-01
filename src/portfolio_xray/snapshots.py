"""Statement semantics: a snapshot is a full statement of an account, never a delta."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from .config import Config
from .db.repo import Repo
from .models import DateSource, Position, SnapshotStatus, Statement, to_cents


@dataclass(frozen=True)
class WriteResult:
    snapshot_id: int
    status: str
    statement_date: date
    date_source: str
    replaced: bool
    position_ids: tuple[int, ...]
    note: str | None = None
    replaces: int | None = None  # the visible snapshot this one will replace
    account_key: str | None = None


def resolve_date(
    st: Statement, as_of: date | None = None, mtime: date | None = None
) -> tuple[date, str]:
    """`--as-of` wins, then the file's own date (content or filename), then the file's mtime."""
    if as_of is not None:
        return as_of, DateSource.OVERRIDE.value
    if st.statement_date is not None:
        return st.statement_date, DateSource.FILE.value
    if mtime is None:
        raise ValueError("statement has no date; pass --as-of")
    return mtime, DateSource.MTIME.value


def position_row(p: Position) -> dict:
    return {
        "symbol": p.symbol,
        "cusip": p.cusip,
        "isin": p.isin,
        "description": p.description,
        "security_type": p.security_type.value if p.security_type else None,
        "quantity": None if p.quantity is None else str(p.quantity),
        "price": None if p.price is None else str(p.price),
        "market_value_cents": p.market_value_cents,
        "currency": p.currency,
        "cost_basis_cents": None if p.cost_basis is None else to_cents(p.cost_basis),
        "flag": p.flag,
        "raw_row": json.dumps(p.raw, sort_keys=True),
    }


def drop_exceeds(prev: tuple[int, int], new: tuple[int, int], pct: float) -> str | None:
    """A reason when the position count or the total value fell by more than `pct` percent."""
    (pc, pv), (nc, nv) = prev, new
    if pc > 0 and (pc - nc) * 100 > pc * pct:
        return f"position count fell from {pc} to {nc}"
    if pv > 0 and (pv - nv) * 100 > pv * pct:
        return f"total value fell from {pv / 100:,.2f} to {nv / 100:,.2f}"
    return None


def write_snapshot(
    repo: Repo,
    account_key: str,
    st: Statement,
    positions: list[Position],
    config: Config,
    *,
    as_of: date | None = None,
    mtime: date | None = None,
    file_hash: str | None = None,
    run_id: int | None = None,
    incomplete: bool = False,
    defer: bool = False,
) -> WriteResult:
    """Write one account's statement as a `building` snapshot, invisible to every view.

    * Nothing is replaced until `finalize` runs, after the exposure rows are built. With
      `defer=False` (tests, simple callers) it runs at once.
    * Quantities and values are never added to an earlier snapshot.
    * A drop of more than `drop_guard_pct` against the previous snapshot holds the new one.
    * An older statement is added as history; the current view stays on the latest date.
    """
    stmt_date, date_source = resolve_date(st, as_of, mtime)
    iso = stmt_date.isoformat()
    existing = repo.find_snapshot(account_key, iso)
    try:
        leftover = repo.find_building(account_key, iso)
        if leftover:  # a dead run's half-built copy
            repo.delete_snapshot(leftover["snapshot_id"], commit=False)
        sid = repo.insert_snapshot(
            account_key, iso, date_source, st.source_id, SnapshotStatus.BUILDING.value,
            st.cash_included, file_hash, run_id,
        )  # fmt: skip
        ids = tuple(repo.insert_position(sid, position_row(p)) for p in positions)
        repo.commit()
    except Exception:
        repo.rollback()
        raise

    status, note = (SnapshotStatus.INCOMPLETE if incomplete else SnapshotStatus.ACTIVE), None
    prev = repo.previous_snapshot(account_key, iso)
    if prev:
        note = drop_exceeds(
            repo.snapshot_stats(prev["snapshot_id"]),
            repo.snapshot_stats(sid),
            config.drop_guard_pct,
        )
        if note:
            status = SnapshotStatus.HELD
    res = WriteResult(
        sid, status.value, stmt_date, date_source, existing is not None, ids, note,
        replaces=existing["snapshot_id"] if existing else None, account_key=account_key,
    )  # fmt: skip
    if not defer:
        finalize(repo, res)
    return res


def finalize(repo: Repo, res: WriteResult) -> None:
    """Make a built snapshot visible: one transaction replaces the old one for the same
    account and date, sets the final status and files the drop-guard review item."""
    review = None
    if res.status == SnapshotStatus.HELD.value:
        review = (
            "drop_guard",
            {"snapshot": res.snapshot_id, "account": res.account_key, "reason": res.note},
        )
    repo.finalize_snapshot(res.snapshot_id, res.status, res.replaces, review)


def confirm_held(repo: Repo, snapshot_id: int) -> None:
    """The user says the drop is real: the snapshot becomes current."""
    snap = repo.get_snapshot(snapshot_id)
    if not snap or snap["status"] != "held":
        raise LookupError(f"snapshot {snapshot_id} is not held")
    repo.set_snapshot_status(snapshot_id, SnapshotStatus.ACTIVE.value)
    _close_drop_items(repo, snapshot_id, "resolved")


def reject_held(repo: Repo, snapshot_id: int) -> None:
    """The user says the export was truncated: the snapshot is deleted."""
    snap = repo.get_snapshot(snapshot_id)
    if not snap or snap["status"] != "held":
        raise LookupError(f"snapshot {snapshot_id} is not held")
    file_hash = snap["file_hash"]
    repo.delete_snapshot(snapshot_id)
    _close_drop_items(repo, snapshot_id, "dismissed")
    if file_hash:
        # The file's import record says "processed", so dropping the same file again would be
        # skipped. A discarded statement is a statement the user did not accept: forget the
        # record (only when no other snapshot came from the same file).
        repo.forget_import_if_unused(file_hash)


def _close_drop_items(repo: Repo, snapshot_id: int, status: str) -> None:
    for item in repo.list_review_items("open", "drop_guard"):
        if json.loads(item["ref"]).get("snapshot") == snapshot_id:
            repo.set_review_status(item["item_id"], status)
