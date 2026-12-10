"""The page's old SQL, kept in the tests only, as an independent reference: a test compares
each engine endpoint with the query it replaced. The pure shaping functions are not copied; they
come from `portfolio_xray.ui.frames`, so every test that uses them exercises the real module.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from portfolio_xray.ui.frames import *  # noqa: F403
from portfolio_xray.ui.frames import (  # noqa: F401
    LEVEL_LABELS,
    LEVELS,
    METHODS,
    STOCK_CLASSES,
    UNKNOWN,
)

HANDLED_ELSEWHERE = ("unclassified", "unknown_account_type", "unnamed_account")


def connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    uri = f"file:{Path(db_path).resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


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
            if col == "account_type" and "Unknown type" in vals:
                clauses.append(
                    f"(account_type IN ({','.join('?' * len(vals))}) OR account_type IS NULL)"
                )
            else:
                clauses.append(f"{col} IN ({','.join('?' * len(vals))})")
            args += list(vals)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", args


def load_exposures(conn: sqlite3.Connection, f: Filters | None = None) -> pd.DataFrame:
    """Current exposure rows (latest snapshot per open account), filtered."""
    where, args = _where(f or Filters())
    df = pd.read_sql_query(
        "SELECT asset_class, region, market_type, cap, style, sector, underlying_name, "
        "source_holding, security_id, method, estimate, value_cents, note, data_as_of, "
        "account_key, "
        f"account_type, institution, label, statement_date FROM v_current_exposures{where}",
        conn,
        params=args,
    )
    for col in ("region", "market_type", "cap", "style", "sector"):
        df[col] = df[col].fillna(UNKNOWN)
    df["account_type"] = df["account_type"].fillna("Unknown type")
    return df


def unclassified_holdings(conn: sqlite3.Connection) -> pd.DataFrame:
    """Current Unclassified holdings, one row per security across accounts, biggest first."""
    return pd.read_sql_query(
        "SELECT p.symbol, p.cusip, p.description, MIN(e.note) AS reason, "
        "SUM(e.value_cents) AS value_cents, COUNT(DISTINCT cs.account_key) AS accounts "
        "FROM exposures e JOIN positions p ON p.position_id = e.position_id "
        "JOIN v_current_snapshots cs ON cs.snapshot_id = e.snapshot_id "
        "WHERE e.method = 'unclassified' "
        "GROUP BY p.symbol, p.cusip, p.description ORDER BY value_cents DESC, p.description",
        conn,
    )


def unclassified_reasons(conn: sqlite3.Connection) -> pd.DataFrame:
    """Why each current Unclassified holding is unclassified, with its value."""
    return pd.read_sql_query(
        "SELECT e.source_holding AS holding, e.note AS reason, SUM(e.value_cents) AS value_cents, "
        "cs.label AS account FROM v_current_exposures e "
        "JOIN v_current_snapshots cs ON cs.snapshot_id = e.snapshot_id "
        "WHERE e.method = 'unclassified' GROUP BY e.position_id ORDER BY value_cents DESC",
        conn,
    )


def account_table(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT cs.label AS account, cs.institution, COALESCE(cs.account_type, 'Unknown type') "
        "AS account_type, cs.statement_date, cs.date_source, cs.status, cs.cash_included, "
        "(SELECT COALESCE(SUM(market_value_cents),0) FROM positions p "
        " WHERE p.snapshot_id = cs.snapshot_id) AS value_cents "
        "FROM v_current_snapshots cs ORDER BY cs.label",
        conn,
    )


def account_options(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT account_key, label, institution, COALESCE(account_type, 'Unknown type') AS "
        "account_type FROM v_current_snapshots ORDER BY label",
        conn,
    )


def review_count(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT kind, COUNT(*) AS n FROM review_items WHERE status = 'open' GROUP BY kind"
    ).fetchall()
    return {r["kind"]: r["n"] for r in rows}


def warnings(conn: sqlite3.Connection, today: date, stale_days: int, mixed_days: int) -> list[str]:
    out = []
    accts = account_table(conn)
    dates = []
    for _, r in accts.iterrows():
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


def held_snapshots(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM snapshots WHERE status = 'held'").fetchone()[0]


def lookthrough_coverage(conn: sqlite3.Connection) -> pd.DataFrame:
    """One row per fund expanded by look-through: filing dates used, the share left in tails,
    and the netted Other/Derivatives share, as a percent of the fund's current dollars."""
    return pd.read_sql_query(
        "SELECT e.source_holding AS fund, MIN(e.data_as_of) AS oldest, "
        "MAX(e.data_as_of) AS newest, "
        "SUM(e.value_cents) AS value_cents, "
        "SUM(CASE WHEN e.underlying_name LIKE 'Other (%names)' THEN e.value_cents ELSE 0 END) "
        "  AS tail_cents, "
        "SUM(CASE WHEN e.asset_class = 'Other' THEN e.value_cents ELSE 0 END) AS other_cents "
        "FROM v_current_exposures e WHERE e.method IN ('lookthrough', 'proxy') "
        "GROUP BY e.source_holding ORDER BY value_cents DESC",
        conn,
    )


def current_snapshot_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM v_current_snapshots").fetchone()[0]


def accounts_for_editing(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT account_key, institution, label, account_type FROM accounts "
        "WHERE status = 'open' ORDER BY (account_type IS NOT NULL), label"
    ).fetchall()


def files_needing_a_name(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT i.file_hash, i.filename, n.name AS given FROM import_files i "
        "LEFT JOIN file_account_names n ON n.file_hash = i.file_hash "
        "WHERE i.status = 'waiting_review' ORDER BY i.filename"
    ).fetchall()


def open_review_items(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(HANDLED_ELSEWHERE))
    return conn.execute(
        f"SELECT * FROM review_items WHERE status = 'open' AND kind NOT IN ({marks}) "  # noqa: S608
        "ORDER BY item_id",
        HANDLED_ELSEWHERE,
    ).fetchall()
