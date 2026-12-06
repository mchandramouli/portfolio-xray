"""Manual classification: save an override, then reclassify current snapshots in place.

Used by `portfolio classify` and the Classify screen. No statement is re-imported: positions
stay as they are and only their exposure rows and review items are rebuilt.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .classify.overrides_file import entry_dict, remove_entry, save_entry
from .classify.precedence import Classifier
from .config import load_overrides
from .db.repo import Repo
from .exposure import build_snapshot


@dataclass(frozen=True)
class SaveResult:
    key: str
    value: str
    snapshots: int  # current snapshots rebuilt
    still_unclassified: bool
    reason: str | None


def holding_key(symbol: str | None, cusip: str | None, description: str) -> tuple[str, str]:
    """How an override matches this holding: symbol, else CUSIP, else description."""
    if symbol:
        return "symbol", symbol
    if cusip:
        return "cusip", cusip
    return "description", description


def reclassify_current(repo: Repo, classifier: Classifier) -> int:
    """Rebuild exposures and `unclassified` review items for every current snapshot."""
    n = 0
    for snap in repo.current_snapshots():
        sid = snap["snapshot_id"]
        built = build_snapshot(repo, sid, classifier, date.fromisoformat(snap["statement_date"]))
        repo.close_review_items(sid, kind="unclassified")
        for pid, reason in built.unclassified:
            ref = {"snapshot": sid, "position": pid, "reason": reason}
            repo.add_review_item("unclassified", ref)
        n += 1
    repo.commit()
    return n


def rebuild_all(repo: Repo, classifier: Classifier, progress=None) -> dict[str, int]:
    """Recompute exposure rows for every stored snapshot, current or not.

    Each snapshot uses the fund filing nearest its statement date (the newest one on or before
    it). Positions are not touched, so the totals cannot change; a position that fails to
    reconcile is rolled back to Unclassified by `build_snapshot`.
    """
    snaps = repo.conn.execute(
        "SELECT snapshot_id, statement_date FROM snapshots "
        "WHERE status IN ('active', 'incomplete') "
        "ORDER BY statement_date, snapshot_id"
    ).fetchall()
    current = {r["snapshot_id"] for r in repo.current_snapshots()}
    rows = unclassified = 0
    for i, snap in enumerate(snaps, 1):
        sid = snap["snapshot_id"]
        built = build_snapshot(repo, sid, classifier, date.fromisoformat(snap["statement_date"]))
        repo.close_review_items(sid, kind="unclassified")
        if sid in current:  # the queue lists current holdings only
            for pid, reason in built.unclassified:
                ref = {"snapshot": sid, "position": pid, "reason": reason}
                repo.add_review_item("unclassified", ref)
        rows += built.rows
        unclassified += len(built.unclassified)
        if progress:
            progress(i, len(snaps))
    repo.commit()
    return {"snapshots": len(snaps), "rows": rows, "unclassified": unclassified}


def save_and_reclassify(
    repo: Repo,
    classifier: Classifier,
    overrides_path: Path,
    key: str,
    value: str,
    *,
    proxy: str | None = None,
    rows: list[dict] | None = None,
    status: str = "confirmed",
) -> SaveResult:
    save_entry(overrides_path, entry_dict(key, value, proxy=proxy, rows=rows, status=status))
    classifier.overrides = load_overrides(overrides_path)
    n = reclassify_current(repo, classifier)
    left = repo.open_unclassified_for(key, value)
    return SaveResult(key, value, n, bool(left), left[0] if left else None)


def remove_and_reclassify(
    repo: Repo, classifier: Classifier, overrides_path: Path, key: str, value: str
) -> int | None:
    """Take one saved classification out of the file and rebuild the current snapshots in the
    same write. The number of snapshots rebuilt, or None when the file has no such entry."""
    if not remove_entry(overrides_path, key, value):
        return None
    classifier.overrides = load_overrides(overrides_path)
    return reclassify_current(repo, classifier)
