"""Read-only queries for the UI. All UI SQL lives here; nothing in this module writes."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

LEVELS = [
    "asset_class", "region", "cap", "style", "sector", "underlying_name", "source_holding",
]  # fmt: skip
LEVEL_LABELS = {
    "asset_class": "Asset class", "region": "Region", "cap": "Cap", "style": "Style",
    "sector": "Sector", "underlying_name": "Underlying", "source_holding": "Source holding",
}  # fmt: skip
UNKNOWN = "Unknown"
METHODS = (
    "manual", "proxy", "lookthrough", "fund_level", "reference", "heuristic", "unclassified",
)  # fmt: skip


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


# --- pure drill logic (unit tested) -------------------------------------------------------
def apply_path(df: pd.DataFrame, path: list[str]) -> pd.DataFrame:
    for level, value in zip(LEVELS, path, strict=False):
        df = df[df[level] == value]
    return df


def level_children(df: pd.DataFrame, path: list[str], level: str | None = None) -> pd.DataFrame:
    """Groups one level below `path`, in cents, largest first. Negative rows sort last."""
    level = level or LEVELS[len(path)]
    sub = apply_path(df, path)
    if sub.empty:
        return pd.DataFrame(columns=[level, "value_cents"])
    return (
        sub.groupby(level, as_index=False)["value_cents"]
        .sum()
        .sort_values(["value_cents", level], ascending=[False, True], ignore_index=True)
    )


def effective_path(df: pd.DataFrame, path: list[str]) -> list[str]:
    """Skip levels whose only value is Unknown, so bonds and cash do not step through empty
    cap, style and sector levels. The path stays a list of real values."""
    path = list(path)
    while len(path) < len(LEVELS) - 1:
        kids = level_children(df, path)
        if len(kids) == 1 and kids.iloc[0, 0] == UNKNOWN:
            path.append(UNKNOWN)
        else:
            break
    return path


def drill_down(df: pd.DataFrame, path: list[str], value: str) -> list[str]:
    if len(path) >= len(LEVELS) - 1:
        return list(path)
    return effective_path(df, [*path, value])


def drill_up(path: list[str], index: int) -> list[str]:
    """Breadcrumb click: index 0 is the root; index i keeps the first i values."""
    return list(path[: max(0, min(index, len(path)))])


def breadcrumb(path: list[str]) -> list[tuple[str, int]]:
    """(label, keep) pairs. Hidden Unknown steps are folded into the step before them."""
    crumbs = [("All", 0)]
    for i, v in enumerate(path, 1):
        if v == UNKNOWN and i < len(path):
            continue
        crumbs.append((v, i))
    return crumbs


def next_level(df: pd.DataFrame, path: list[str]) -> str | None:
    path = effective_path(df, path)
    return LEVELS[len(path)] if len(path) < len(LEVELS) else None


def fmt_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def pct(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "0.0%"


# --- coverage ----------------------------------------------------------------------------
def method_share(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("method", as_index=False)["value_cents"].sum()
    total = int(g["value_cents"].sum())
    g["share"] = g["value_cents"].map(lambda v: pct(int(v), total))
    order = {m: i for i, m in enumerate(METHODS)}
    return g.sort_values("method", key=lambda s: s.map(order)).reset_index(drop=True)


def estimate_share(df: pd.DataFrame) -> tuple[int, int]:
    """(dollars from override entries marked estimate, dollars in total), in cents."""
    return int(df.loc[df["estimate"] == 1, "value_cents"].sum()), int(df["value_cents"].sum())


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


# --- Phase 2: top names, overlap, look-through coverage ---------------------------------------
STOCK_CLASSES = ("US Equity", "Intl Equity")


def market_type_coverage(df: pd.DataFrame) -> tuple[int, int]:
    """(look-through stock dollars with a market-type value, all look-through stock dollars).
    US rows carry "US", so only real gaps count as Unknown."""
    stocks = df[(df["method"] == "lookthrough") & df["asset_class"].isin(STOCK_CLASSES)]
    known = stocks[stocks["market_type"] != UNKNOWN]
    return int(known["value_cents"].sum()), int(stocks["value_cents"].sum())


def top_names(df: pd.DataFrame, n: int = 25) -> pd.DataFrame:
    """Largest underlying securities across all funds and direct holdings.

    Rows with a security ID are grouped by it, so the same company held directly and through
    three funds is one line. Single stocks only: funds, trusts, private funds, look-through
    tails, bond groups, cash and Other are left out.
    """
    named = df[
        df["security_id"].notna()
        & df["asset_class"].isin(STOCK_CLASSES)
        & ~df["method"].isin(["fund_level", "unclassified"])
    ]
    if named.empty:
        return pd.DataFrame(columns=["name", "value_cents", "share", "held_through", "funds"])
    total = int(df["value_cents"].sum())
    g = (
        named.groupby("security_id")
        .agg(
            name=("underlying_name", "first"),
            value_cents=("value_cents", "sum"),
            funds=("source_holding", lambda s: sorted(set(s))),
        )
        .reset_index()
    )
    g["held_through"] = g["funds"].map(len)
    g["funds"] = g["funds"].map(", ".join)
    g["share"] = g["value_cents"].map(lambda v: pct(int(v), total))
    return (
        g.sort_values("value_cents", ascending=False)
        .head(n)
        .reset_index(drop=True)[["name", "value_cents", "share", "held_through", "funds"]]
    )


def overlap_matrix(df: pd.DataFrame, min_value_cents: int = 0) -> pd.DataFrame:
    """Overlap between funds: the share of the smaller fund's look-through dollars that sit in
    securities the other also holds. Symmetric in the pair; the diagonal is 100.

    Funds with no named underlying securities (fund-level rows only) do not appear.
    """
    named = df[df["security_id"].notna() & (df["method"].isin(["lookthrough", "proxy"]))]
    named = named[named["asset_class"].isin(["US Equity", "Intl Equity"])]
    by_fund = named.groupby(["source_holding", "security_id"])["value_cents"].sum().reset_index()
    totals = by_fund.groupby("source_holding")["value_cents"].sum()
    funds = [f for f in totals.sort_values(ascending=False).index if totals[f] > min_value_cents]
    weights = {
        f: (g.set_index("security_id")["value_cents"] / totals[f]).to_dict()
        for f, g in by_fund.groupby("source_holding")
        if f in funds
    }
    m = pd.DataFrame(index=funds, columns=funds, dtype=float)
    for a in funds:
        for b in funds:
            wa, wb = weights[a], weights[b]
            m.loc[a, b] = 100.0 * sum(min(wa[k], wb[k]) for k in wa.keys() & wb.keys())
    return m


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


def lookthrough_table(cov: pd.DataFrame) -> pd.DataFrame:
    """Display columns and the 10% flag for `lookthrough_coverage`."""
    out = cov.copy()
    tot = out["value_cents"].where(out["value_cents"] != 0, 1)
    out["tail_share"] = (100.0 * out["tail_cents"] / tot).round(1)
    out["other_share"] = (100.0 * out["other_cents"] / tot).round(1)
    out["flag"] = out["other_share"].abs().gt(10.0).map({True: "OTHER OVER 10%", False: ""})
    out["filings"] = out.apply(
        lambda r: r["oldest"] if r["oldest"] == r["newest"] else f"{r['oldest']} to {r['newest']}",
        axis=1,
    )
    return out[["fund", "filings", "tail_share", "other_share", "flag"]]


def dollars_by_filing_date(df: pd.DataFrame) -> pd.DataFrame:
    """Look-through dollars by the date of the filing they came from."""
    lt = df[df["method"].isin(["lookthrough", "proxy"])]
    g = lt.groupby("data_as_of", as_index=False)["value_cents"].sum()
    return g.sort_values("data_as_of").reset_index(drop=True)


def share_by_method_group(df: pd.DataFrame) -> dict[str, float]:
    """Percent of dollars that are `lookthrough`, `proxy` or `manual` (the Phase 2 target)."""
    total = int(df["value_cents"].sum())
    if not total:
        return {"resolved": 0.0, "unclassified": 0.0}
    resolved = int(df[df["method"].isin(["lookthrough", "proxy", "manual"])]["value_cents"].sum())
    unc = int(df[df["method"] == "unclassified"]["value_cents"].sum())
    return {"resolved": 100.0 * resolved / total, "unclassified": 100.0 * unc / total}


# --- processing view (read-only) -------------------------------------------------------------
def latest_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT 1").fetchone()


def run_files(conn: sqlite3.Connection, run_id: int) -> list[sqlite3.Row]:
    """The files of one run, in order. Older runs keep their rows and are never read here."""
    return conn.execute(
        "SELECT * FROM sync_files WHERE run_id = ? ORDER BY position", (run_id,)
    ).fetchall()


def run_activity(conn: sqlite3.Connection, run_id: int, limit: int = 6) -> list[str]:
    rows = conn.execute(
        "SELECT text FROM sync_activity WHERE run_id = ? ORDER BY activity_id DESC LIMIT ?",
        (run_id, limit),
    ).fetchall()
    return [r[0] for r in reversed(rows)]


def current_snapshot_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM v_current_snapshots").fetchone()[0]


# --- accounts and review items for the web app (read-only) -------------------------------------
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


# kinds with their own screen are left out of the plain list
HANDLED_ELSEWHERE = ("unclassified", "unknown_account_type", "unnamed_account")


def open_review_items(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(HANDLED_ELSEWHERE))
    return conn.execute(
        f"SELECT * FROM review_items WHERE status = 'open' AND kind NOT IN ({marks}) "  # noqa: S608
        "ORDER BY item_id",
        HANDLED_ELSEWHERE,
    ).fetchall()


def sec_contact_set(data_dir) -> bool:
    from pathlib import Path as _P

    from portfolio_xray.config import ConfigError, load_config

    try:
        return bool(load_config(_P(data_dir) / "config" / "config.yaml").sec_contact())
    except ConfigError:
        return False
