"""Every read the page needs, as plain rows. All read SQL lives here and in `db/repo.py`.

Each function takes a read connection and returns JSON-ready data: money in integer cents, no
clear account number (labels carry the last four digits, keys are salted hashes), file names
with long digit runs masked. They read only committed rows, so a snapshot still `building` is
never in them (the views exclude it).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

UNKNOWN = "Unknown"
EXPOSURE_COLUMNS = (
    "asset_class", "region", "market_type", "cap", "style", "sector", "underlying_name",
    "source_holding", "security_id", "method", "estimate", "value_cents", "note", "data_as_of",
    "account_key", "account_type", "institution", "label", "statement_date",
)  # fmt: skip
DIMENSIONS = ("region", "market_type", "cap", "style", "sector")
HANDLED_ELSEWHERE = ("unclassified", "unknown_account_type", "unnamed_account")


@dataclass(frozen=True)
class Filters:
    accounts: tuple[str, ...] = ()
    account_types: tuple[str, ...] = ()
    institutions: tuple[str, ...] = ()


def _where(f: Filters) -> tuple[str, list]:
    clauses, args = [], []
    for col, vals in (
        ("account_key", f.accounts), ("account_type", f.account_types),
        ("institution", f.institutions),
    ):  # fmt: skip
        if vals:
            marks = ",".join("?" * len(vals))
            if col == "account_type" and "Unknown type" in vals:
                clauses.append(f"(account_type IN ({marks}) OR account_type IS NULL)")
            else:
                clauses.append(f"{col} IN ({marks})")
            args += list(vals)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", args


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


# --- exposures -----------------------------------------------------------------------------
def exposures(conn: sqlite3.Connection, f: Filters | None = None) -> dict:
    """Current exposure rows (latest snapshot per open account), filtered, as columns + rows.
    Unknown dimensions read as "Unknown" and a missing account type as "Unknown type"."""
    where, args = _where(f or Filters())
    cur = conn.execute(
        f"SELECT {', '.join(EXPOSURE_COLUMNS)} FROM v_current_exposures{where}",  # noqa: S608
        args,
    )
    idx = {c: i for i, c in enumerate(EXPOSURE_COLUMNS)}
    out = []
    for r in cur.fetchall():
        row = list(r)
        for c in DIMENSIONS:
            if row[idx[c]] is None:
                row[idx[c]] = UNKNOWN
        if row[idx["account_type"]] is None:
            row[idx["account_type"]] = "Unknown type"
        out.append(row)
    return {"columns": list(EXPOSURE_COLUMNS), "rows": out}


def filter_options(conn: sqlite3.Connection) -> list[dict]:
    return _rows(
        conn.execute(
            "SELECT account_key, shown_name AS label, institution, "
            "COALESCE(account_type, 'Unknown type') AS account_type "
            "FROM v_current_snapshots ORDER BY shown_name"
        )
    )


# --- coverage ------------------------------------------------------------------------------
def accounts_table(conn: sqlite3.Connection) -> list[dict]:
    return _rows(
        conn.execute(
            "SELECT cs.shown_name AS account, cs.institution, "
            "COALESCE(cs.account_type, 'Unknown type') AS account_type, cs.statement_date, "
            "cs.date_source, cs.status, cs.cash_included, "
            "(SELECT COALESCE(SUM(market_value_cents),0) FROM positions p "
            " WHERE p.snapshot_id = cs.snapshot_id) AS value_cents "
            "FROM v_current_snapshots cs ORDER BY cs.shown_name"
        )
    )


def unclassified_reasons(conn: sqlite3.Connection) -> list[dict]:
    """Why each current Unclassified holding is unclassified, with its value."""
    return _rows(
        conn.execute(
            "SELECT e.source_holding AS holding, e.note AS reason, SUM(e.value_cents) AS "
            "value_cents, cs.shown_name AS account FROM v_current_exposures e "
            "JOIN v_current_snapshots cs ON cs.snapshot_id = e.snapshot_id "
            "WHERE e.method = 'unclassified' GROUP BY e.position_id ORDER BY value_cents DESC"
        )
    )


def lookthrough_coverage(conn: sqlite3.Connection) -> list[dict]:
    """One row per fund expanded by look-through: filing dates used, the share left in tails,
    and the netted Other/Derivatives share, as a percent of the fund's current dollars."""
    return _rows(
        conn.execute(
            "SELECT e.source_holding AS fund, MIN(e.data_as_of) AS oldest, "
            "MAX(e.data_as_of) AS newest, SUM(e.value_cents) AS value_cents, "
            "SUM(CASE WHEN e.underlying_name LIKE 'Other (%names)' THEN e.value_cents ELSE 0 END) "
            "  AS tail_cents, "
            "SUM(CASE WHEN e.asset_class = 'Other' THEN e.value_cents ELSE 0 END) AS other_cents "
            "FROM v_current_exposures e WHERE e.method IN ('lookthrough', 'proxy') "
            "GROUP BY e.source_holding ORDER BY value_cents DESC"
        )
    )


def warnings(conn: sqlite3.Connection, today: date, stale_days: int, mixed_days: int) -> list[str]:
    out, dates = [], []
    for r in accounts_table(conn):
        d = date.fromisoformat(r["statement_date"])
        dates.append(d)
        if today - d > timedelta(days=stale_days):
            out.append(f"Stale: {r['account']} last statement {d} ({(today - d).days} days ago)")
        if r["status"] == "incomplete":
            out.append(
                f"Incomplete snapshot: {r['account']} (a row has no value or a total differs)"
            )
        if not r["cash_included"]:
            out.append(f"Cash not included: {r['account']} (export has no cash balance)")
        if r["date_source"] == "mtime":
            out.append(f"Date from file modified time: {r['account']}")
    if dates and (max(dates) - min(dates)).days > mixed_days:
        out.append(
            f"Mixed statement dates: {min(dates)} to {max(dates)} "
            f"({(max(dates) - min(dates)).days} days apart); the total mixes dates"
        )
    return out


def refresh_line(conn: sqlite3.Connection) -> str | None:
    """The sentence the latest finished run wrote about lookups it could not refresh, if any.
    One plain line, no amount."""
    import json

    row = conn.execute(
        "SELECT report FROM sync_runs WHERE status = 'done' AND report IS NOT NULL "
        "ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    try:
        return (json.loads(row[0]).get("refresh_failures") or {}).get("line")
    except ValueError:
        return None


# --- review --------------------------------------------------------------------------------
def review_counts(conn: sqlite3.Connection) -> dict:
    """Open review items by kind, and the number of snapshots held after a sharp drop."""
    rows = conn.execute(
        "SELECT kind, COUNT(*) AS n FROM review_items WHERE status = 'open' GROUP BY kind"
    ).fetchall()
    held = conn.execute("SELECT COUNT(*) FROM snapshots WHERE status = 'held'").fetchone()[0]
    return {"by_kind": {r["kind"]: r["n"] for r in rows}, "held_snapshots": held}


def unclassified_holdings(conn: sqlite3.Connection) -> list[dict]:
    """Current Unclassified holdings, one row per security across accounts, biggest first."""
    return _rows(
        conn.execute(
            "SELECT p.symbol, p.cusip, p.description, MIN(e.note) AS reason, "
            "SUM(e.value_cents) AS value_cents, COUNT(DISTINCT cs.account_key) AS accounts "
            "FROM exposures e JOIN positions p ON p.position_id = e.position_id "
            "JOIN v_current_snapshots cs ON cs.snapshot_id = e.snapshot_id "
            "WHERE e.method = 'unclassified' "
            "GROUP BY p.symbol, p.cusip, p.description ORDER BY value_cents DESC, p.description"
        )
    )


def saved_classifications(conn: sqlite3.Connection, entries) -> list[dict]:
    """Each saved entry with the holding it applies to now: the first matching description and
    the dollars in the current exposures of every position the entry matches (symbol, CUSIP or
    description, equal after trimming and upper-casing, as a save matches). An entry that
    applies to nothing held has `description` None and `value_cents` 0."""
    out = []
    for e in entries:
        col = e.key if e.key in ("symbol", "cusip", "description") else None
        row = conn.execute(
            f"SELECT MIN(p.description) AS description, "  # noqa: S608
            f"COALESCE(SUM(x.value_cents), 0) AS value_cents, COUNT(DISTINCT p.position_id) AS n "
            f"FROM positions p JOIN v_current_snapshots cs ON cs.snapshot_id = p.snapshot_id "
            f"LEFT JOIN exposures x ON x.position_id = p.position_id "
            f"WHERE UPPER(TRIM(p.{col})) = ?",
            (e.value,),
        ).fetchone()
        out.append(
            {
                "key": e.key, "value": e.value, "proxy": e.proxy,
                "rows": [{k: v for k, v in vars(r).items() if v is not None} for r in e.rows],
                "status": e.status,
                "description": row["description"] if row["n"] else None,
                "value_cents": int(row["value_cents"]) if row["n"] else 0,
            }
        )  # fmt: skip
    return out


def accounts_for_editing(conn: sqlite3.Connection) -> list[dict]:
    """Open accounts with the date their current holdings are as of and the moment the app read
    that statement, a full UTC timestamp (both None for an account with no visible snapshot).
    The page turns the timestamp into the user's own date. Ordered by the fixed `label` only, so
    a row never moves when its type or friendly name is set; the page draws them in this order."""
    return _rows(
        conn.execute(
            "SELECT a.account_key, a.institution, a.label, a.friendly_name, a.shown_name, "
            "a.account_type, cs.statement_date, cs.imported_at "
            "FROM v_accounts a LEFT JOIN v_current_snapshots cs ON cs.account_key = a.account_key "
            "WHERE a.status = 'open' ORDER BY a.label"
        )
    )


def accounts_all(conn: sqlite3.Connection) -> list[dict]:
    """Every account with its status and latest statement date (for the command line)."""
    latest = {
        r["account_key"]: r["statement_date"]
        for r in conn.execute(
            "SELECT a.account_key, MAX(s.statement_date) AS statement_date FROM accounts a "
            "JOIN snapshots s ON s.account_key = a.account_key "
            "WHERE s.status IN ('active', 'incomplete') GROUP BY a.account_key"
        )
    }
    rows = _rows(
        conn.execute(
            "SELECT account_key, institution, label, friendly_name, shown_name, account_type, "
            "status FROM v_accounts ORDER BY shown_name"
        )
    )
    for r in rows:
        r["latest_statement"] = latest.get(r["account_key"])
    return rows


def review_list(conn: sqlite3.Connection, status: str | None = "open") -> list[dict]:
    """Review items of every kind, for the command line. `status` None means all."""
    import json

    from ..progress import mask_name

    sql, args = "SELECT item_id, kind, status, ref FROM review_items", []
    if status:
        sql += " WHERE status = ?"
        args.append(status)
    out = []
    for r in conn.execute(sql + " ORDER BY item_id", args):
        ref = json.loads(r["ref"])
        if isinstance(ref.get("file"), str):
            ref["file"] = mask_name(ref["file"])
        out.append({"item_id": r["item_id"], "kind": r["kind"], "status": r["status"], "ref": ref})
    return out


def files_needing_a_name(conn: sqlite3.Connection) -> list[dict]:
    from ..progress import mask_name

    rows = _rows(
        conn.execute(
            "SELECT i.file_hash, i.filename, n.name AS given FROM import_files i "
            "LEFT JOIN file_account_names n ON n.file_hash = i.file_hash "
            "WHERE i.status = 'waiting_review' ORDER BY i.filename"
        )
    )
    for r in rows:
        r["filename"] = mask_name(r["filename"])
    return rows


def open_review_items(conn: sqlite3.Connection) -> list[dict]:
    marks = ",".join("?" * len(HANDLED_ELSEWHERE))
    rows = conn.execute(
        f"SELECT item_id, kind, ref FROM review_items WHERE status = 'open' "  # noqa: S608
        f"AND kind NOT IN ({marks}) ORDER BY item_id",
        HANDLED_ELSEWHERE,
    ).fetchall()
    import json

    from ..progress import mask_name

    out = []
    for r in rows:
        ref = json.loads(r["ref"])
        if isinstance(ref.get("file"), str):
            ref["file"] = mask_name(ref["file"])
        out.append({"item_id": r["item_id"], "kind": r["kind"], "ref": ref})
    return out


def current_snapshot_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM v_current_snapshots").fetchone()[0]


# --- projection ------------------------------------------------------------------------------
def class_totals(conn: sqlite3.Connection, f: Filters | None = None) -> dict[str, int]:
    """Cents per asset class over the current exposure rows of every open account, or of the
    accounts the filters leave."""
    where, args = _where(f or Filters())
    cur = conn.execute(
        f"SELECT asset_class, SUM(value_cents) FROM v_current_exposures{where} "  # noqa: S608
        "GROUP BY asset_class",
        args,
    )
    return {cls: int(cents or 0) for cls, cents in cur.fetchall()}


def count_accounts(conn: sqlite3.Connection, f: Filters | None = None) -> tuple[int, int]:
    """(accounts the filters leave, open accounts with a current statement)."""
    where, args = _where(f or Filters())
    mine = conn.execute(
        f"SELECT COUNT(*) FROM v_current_snapshots{where}",
        args,  # noqa: S608
    ).fetchone()[0]
    every = conn.execute("SELECT COUNT(*) FROM v_current_snapshots").fetchone()[0]
    return int(mine), int(every)


def has_accounts(conn: sqlite3.Connection) -> bool:
    """Whether any account is known at all (open or closed)."""
    return conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() is not None
