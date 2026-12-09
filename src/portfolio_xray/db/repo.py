"""All SQL for writing app data lives here; the read SQL the page needs is in engine/queries.py."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .connection import connect
from .migrate import migrate


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def backup_connection(conn: sqlite3.Connection, path: str | Path) -> None:
    """A consistent copy of what `conn` can see, written to `path`. With a read-only connection
    that is the last committed state: it never waits for a writer and never includes a
    transaction still open (a snapshot being built)."""
    dest = sqlite3.connect(str(path))
    try:
        conn.backup(dest)
    finally:
        dest.close()


class Repo:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    @classmethod
    def open(cls, path: str | Path) -> Repo:
        conn = connect(path)
        migrate(conn)
        return cls(conn)

    def close(self) -> None:
        self.conn.close()

    # --- bundle: the lookup (cache) tables only -----------------------------------------
    BUNDLE_TABLES = (  # parents first: fund_holdings points at securities and fund_filings
        "securities", "funds", "fund_filings", "fund_holdings", "identifier_map",
        "reference_sets", "fund_profiles",
    )  # fmt: skip

    LOOKUP_TABLES = (*BUNDLE_TABLES, "fund_no_filing")  # kept by a purge; every other table is not

    def user_tables(self) -> list[str]:
        """Every table that is not a lookup table (and not the migration ledger): what a purge
        empties. A table added later is emptied too until it is put on the lookup list; a test
        fails until its author has decided which list it belongs to."""
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        skip = {*self.LOOKUP_TABLES, "schema_migrations", "sqlite_sequence"}
        return sorted(r[0] for r in rows if r[0] not in skip)

    def purge_user_data(self) -> int:
        """Empty every user table in one transaction, deleted bytes overwritten (secure_delete)
        so a page that held a deleted row holds zeros. Foreign keys are checked at the commit,
        so the order does not matter. Returns the number of tables emptied. Lookups untouched."""
        tables = self.user_tables()
        self.conn.execute("PRAGMA secure_delete = ON")
        try:
            self.conn.execute("PRAGMA defer_foreign_keys = ON")
            for t in tables:
                self.conn.execute(f"DELETE FROM {t}")  # noqa: S608
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self.conn.execute("PRAGMA secure_delete = OFF")
        return len(tables)

    def erase_free_space(self) -> None:
        """Leave nothing of a deleted row in the file or its side files: move the log into the
        file, rewrite the file without its free pages (VACUUM), and cut the log to nothing."""
        self.conn.commit()
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def is_empty_of_lookups(self) -> bool:
        """True for a database that has never been seeded or used: no lookup rows at all."""
        return all(
            self.conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() is None  # noqa: S608
            for t in self.BUNDLE_TABLES
        )

    def copy_lookup_tables(
        self, other_path: str | Path, *, replace: bool = False
    ) -> dict[str, int]:
        """Copy the lookup tables from another database file into this one (columns present in
        both). Reads nothing else from it. Returns rows copied per table."""
        self.conn.commit()
        self.conn.execute("ATTACH DATABASE ? AS src", (str(other_path),))  # only SELECTed from
        out: dict[str, int] = {}
        try:
            have = {r[0] for r in self.conn.execute("SELECT name FROM src.sqlite_master")}
            self.conn.execute("BEGIN IMMEDIATE")
            for t in self.BUNDLE_TABLES:
                if t not in have:
                    continue
                mine = [r[1] for r in self.conn.execute(f"PRAGMA main.table_info({t})")]
                theirs = {r[1] for r in self.conn.execute(f"PRAGMA src.table_info({t})")}
                cols = ", ".join(c for c in mine if c in theirs)
                verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
                cur = self.conn.execute(
                    f"{verb} INTO main.{t} ({cols}) SELECT {cols} FROM src.{t}"  # noqa: S608
                )
                out[t] = cur.rowcount
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self.conn.execute("DETACH DATABASE src")
        return out

    # --- sync runs, report inputs, backup ----------------------------------------------
    def finish_sync_run(self, run_id: int, status: str, report_json: str | None) -> None:
        if status not in ("done", "failed", "interrupted"):
            raise ValueError(status)
        self.conn.execute(
            "UPDATE sync_runs SET status = ?, finished_at = ?, report = ? WHERE run_id = ?",
            (status, now(), report_json, run_id),
        )
        self.conn.commit()

    def get_sync_run(self, run_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM sync_runs WHERE run_id = ?", (run_id,)).fetchone()

    def start_sync_run(self) -> int:
        cur = self.conn.execute(
            "INSERT INTO sync_runs (started_at, status) VALUES (?, 'running')", (now(),)
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def recover_on_start(self) -> dict[str, int]:
        """What a stop or a kill left behind, cleared once when the engine starts: every run
        still recorded as running becomes interrupted, and every snapshot still being built is
        deleted. This is the only recovery."""
        dead = [int(r["run_id"]) for r in self.running_sync_runs()]
        for rid in dead:
            self._interrupt_run(rid, "interrupted")
        building = self._discard_unfinished_imports()
        self.conn.commit()
        return {"runs": len(dead), "building": building}

    def abort_run(self, run_id: int, status: str = "interrupted") -> None:
        """End a run that did not finish and discard the snapshot being built, so no view
        shows a half-built one."""
        if status not in ("failed", "interrupted"):
            raise ValueError(status)
        self._interrupt_run(run_id, status)
        self._discard_unfinished_imports()
        self.conn.commit()

    def set_file_account_name(self, file_hash: str, name: str) -> None:
        self.conn.execute(
            "INSERT INTO file_account_names (file_hash, name, created_at) VALUES (?,?,?) "
            "ON CONFLICT(file_hash) DO UPDATE SET name = excluded.name",
            (file_hash, name, now()),
        )
        self.conn.commit()

    def get_file_account_name(self, file_hash: str) -> str | None:
        r = self.conn.execute(
            "SELECT name FROM file_account_names WHERE file_hash = ?", (file_hash,)
        ).fetchone()
        return r[0] if r else None

    def running_sync_runs(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM sync_runs WHERE status = 'running' ORDER BY run_id"
        ).fetchall()

    def _interrupt_run(self, run_id: int, status: str = "interrupted") -> None:
        self.conn.execute(
            "UPDATE sync_runs SET status = ?, finished_at = ? WHERE run_id = ?",
            (status, now(), run_id),
        )

    def _discard_unfinished_imports(self) -> int:
        ids = [
            r[0]
            for r in self.conn.execute(
                "SELECT snapshot_id FROM snapshots WHERE status = 'building'"
            )
        ]
        for sid in ids:
            self.delete_snapshot(sid, commit=False)
        return len(ids)

    def max_review_item_id(self) -> int:
        return int(
            self.conn.execute("SELECT COALESCE(MAX(item_id), 0) FROM review_items").fetchone()[0]
        )

    def review_items_after(self, item_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM review_items WHERE item_id > ? AND status = 'open' ORDER BY item_id",
            (item_id,),
        ).fetchall()

    def security_names(self) -> dict[str, str | None]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT security_id, name FROM securities")}

    def held_symbols(self) -> list[str]:
        """Symbols of the positions in every open account's current snapshot."""
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT DISTINCT p.symbol FROM positions p "
                "JOIN v_current_snapshots cs ON cs.snapshot_id = p.snapshot_id "
                "WHERE p.symbol IS NOT NULL AND p.symbol != '' ORDER BY p.symbol"
            )
        ]

    def held_position_rows(self) -> list[sqlite3.Row]:
        """The distinct (symbol, cusip, description, security_type, flag) of the positions in
        every open account's current snapshot, for deciding how each would be classified."""
        return self.conn.execute(
            "SELECT DISTINCT p.symbol, p.cusip, p.description, p.security_type, p.flag "
            "FROM positions p JOIN v_current_snapshots cs ON cs.snapshot_id = p.snapshot_id "
            "WHERE p.symbol IS NOT NULL AND p.symbol != ''"
        ).fetchall()

    def stale_provider_tickers(
        self, cutoff: str, tickers: list[str]
    ) -> tuple[list[str], list[str]]:
        """(fund tickers, security tickers) among `tickers` whose cached provider answer was
        fetched before `cutoff` (ISO timestamp)."""
        funds, secs = [], []
        for t in dict.fromkeys(tickers):
            r = self.conn.execute(
                "SELECT fetched_at FROM fund_profiles WHERE fund_ticker = ?", (t,)
            ).fetchone()
            if r and r[0] and r[0] < cutoff:  # no fetch date = a placeholder, not stale
                funds.append(t)
            r = self.conn.execute(
                "SELECT fetched_at FROM securities WHERE security_id = ?", (f"TICKER:{t}",)
            ).fetchone()
            if r and r[0] and r[0] < cutoff:
                secs.append(t)
        return funds, secs

    def unanswered_provider_tickers(self, tickers: list[str]) -> list[str]:
        """Among `tickers`, those held as an open "provider does not know this symbol" item with
        no stored answer at all (no security row, no fund profile): a lookup that failed with
        nothing stored. A symbol the provider really does not know has an UNKNOWN row, so it is
        not here."""
        reason = "provider does not know this symbol"
        asked = {
            r[0].upper()
            for r in self.conn.execute(
                "SELECT p.symbol FROM review_items r "
                "JOIN positions p ON p.position_id = json_extract(r.ref, '$.position') "
                "WHERE r.kind = 'unclassified' AND r.status = 'open' "
                "AND json_extract(r.ref, '$.reason') = ?",
                (reason,),
            )
            if r[0]
        }
        out = []
        for t in dict.fromkeys(tickers):
            if t.upper() not in asked:
                continue
            if self.conn.execute(
                "SELECT 1 FROM securities WHERE security_id = ?", (f"TICKER:{t}",)
            ).fetchone() or self.get_fund_profile(t):
                continue
            out.append(t)
        return out

    def funds_without_filing(self, tickers: list[str]) -> list[tuple[str, str]]:
        """(series_id, cik) of the funds among `tickers` that have an SEC series and no stored
        filing at all."""
        out = []
        for t in dict.fromkeys(tickers):
            r = self.conn.execute(
                "SELECT f.series_id, f.cik FROM funds f WHERE f.fund_ticker = ? AND NOT EXISTS "
                "(SELECT 1 FROM fund_filings ff WHERE ff.series_id = f.series_id)",
                (t,),
            ).fetchone()
            if r and (r["series_id"], r["cik"]) not in out:
                out.append((r["series_id"], r["cik"]))
        return out

    def stale_filing_series(self, cutoff: str, tickers: list[str]) -> list[tuple[str, str]]:
        """(series_id, cik) of the funds among `tickers` whose newest stored filing was fetched
        before `cutoff`."""
        out = []
        for t in dict.fromkeys(tickers):
            r = self.conn.execute(
                "SELECT f.series_id, f.cik, MAX(ff.fetched_at) AS got FROM funds f "
                "JOIN fund_filings ff ON ff.series_id = f.series_id "
                "WHERE f.fund_ticker = ? GROUP BY f.series_id",
                (t,),
            ).fetchone()
            if r and r["got"] and r["got"] < cutoff and (r["series_id"], r["cik"]) not in out:
                out.append((r["series_id"], r["cik"]))
        return out

    def new_security_ids(self, snapshot_ids: list[int]) -> list[tuple[str, str | None]]:
        """(security_id, name) of the securities these snapshots hold *directly* (a position of
        its own, not a stock seen through a fund) and that no other snapshot holds directly.

        Look-through exposure rows name thousands of underlying stocks the user never bought;
        counting them said "8,010 new securities" for a portfolio of 320 positions."""
        if not snapshot_ids:
            return []
        marks = ",".join("?" * len(snapshot_ids))
        direct = (  # an exposure row that is its own position: the position's symbol is its source
            "FROM exposures e JOIN positions p ON p.position_id = e.position_id "
            "JOIN securities s ON s.security_id = e.security_id "
            "WHERE e.security_id IS NOT NULL AND e.method NOT IN ('lookthrough', 'proxy') "
            "AND e.snapshot_id"
        )
        rows = self.conn.execute(
            f"SELECT DISTINCT e.security_id, s.name {direct} IN ({marks}) "  # noqa: S608
            f"AND e.security_id NOT IN (SELECT e.security_id {direct} NOT IN ({marks})) "
            f"ORDER BY s.name",
            [*snapshot_ids, *snapshot_ids],
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def forget_import_if_unused(self, file_hash: str) -> bool:
        """Remove a file's import record when no snapshot is left that came from it, so the
        same file can be imported again."""
        left = self.conn.execute(
            "SELECT 1 FROM snapshots WHERE file_hash = ? LIMIT 1", (file_hash,)
        ).fetchone()
        if left:
            return False
        self.conn.execute("DELETE FROM import_files WHERE file_hash = ?", (file_hash,))
        self.conn.commit()
        return True

    def close_unnamed_items_for(self, file_hash: str) -> int:
        """Close the open `unnamed_account` item of this file: it has been named and imported.
        Other files' items are left open."""
        cur = self.conn.execute(
            "UPDATE review_items SET status = 'resolved', resolved_at = ? "
            "WHERE kind = 'unnamed_account' AND status = 'open' "
            "AND json_extract(ref, '$.file_hash') = ?",
            (now(), file_hash),
        )
        self.conn.commit()
        return cur.rowcount

    def mark_filing_checked(self, filing_id: int) -> None:
        """Stamp a stored filing as just checked. The filing itself is never rewritten."""
        self.conn.execute(
            "UPDATE fund_filings SET fetched_at = ? WHERE filing_id = ?", (now(), filing_id)
        )
        self.conn.commit()

    def backup_to(self, path: str | Path) -> None:
        """A consistent copy of the database, safe while another connection is writing."""
        dest = sqlite3.connect(str(path))
        try:
            self.conn.backup(dest)
        finally:
            dest.close()

    # --- generic -----------------------------------------------------------------
    def tables(self) -> set[str]:
        rows = self.conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")
        return {r[0] for r in rows}

    # --- accounts ----------------------------------------------------------------
    def get_account(self, account_key: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM v_accounts WHERE account_key = ?", (account_key,)
        ).fetchone()

    def list_accounts(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM v_accounts ORDER BY institution, label").fetchall()

    def insert_account(
        self,
        account_key: str,
        institution: str,
        label: str,
        authoritative_source: str,
        account_type: str | None = None,
        number_hash: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO accounts (account_key, institution, label, account_type, "
            "authoritative_source, number_hash) VALUES (?, ?, ?, ?, ?, ?)",
            (account_key, institution, label, account_type, authoritative_source, number_hash),
        )
        self.conn.commit()

    def update_account(self, account_key: str, **fields: object) -> None:
        allowed = {
            "label",
            "friendly_name",
            "account_type",
            "authoritative_source",
            "status",
            "closed_on",
            "duplicate_of",
        }
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"cannot update {sorted(bad)}")
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(
            f"UPDATE accounts SET {sets} WHERE account_key = ?",  # noqa: S608 - keys whitelisted
            (*fields.values(), account_key),
        )
        self.conn.commit()

    # --- review queue -------------------------------------------------------------
    def add_review_item(
        self, kind: str, ref: dict, dedupe: bool = True, commit: bool = True
    ) -> int:

        payload = json.dumps(ref, sort_keys=True)
        if dedupe:
            row = self.conn.execute(
                "SELECT item_id FROM review_items WHERE kind = ? AND ref = ? AND status = 'open'",
                (kind, payload),
            ).fetchone()
            if row:
                return row[0]
        cur = self.conn.execute(
            "INSERT INTO review_items (kind, ref, created_at) VALUES (?, ?, ?)",
            (kind, payload, now()),
        )
        if commit:
            self.conn.commit()
        return int(cur.lastrowid)

    def list_review_items(self, status: str | None = "open", kind: str | None = None):
        sql, args = "SELECT * FROM review_items WHERE 1=1", []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        return self.conn.execute(sql + " ORDER BY item_id", args).fetchall()

    def set_review_status(self, item_id: int, status: str) -> bool:
        if status not in ("open", "resolved", "dismissed"):
            raise ValueError(status)
        cur = self.conn.execute(
            "UPDATE review_items SET status = ?, resolved_at = ? WHERE item_id = ?",
            (status, None if status == "open" else now(), item_id),
        )
        self.conn.commit()
        return cur.rowcount == 1

    def resolve_review_where(self, kind: str, ref: dict, status: str = "resolved") -> int:

        cur = self.conn.execute(
            "UPDATE review_items SET status = ?, resolved_at = ? "
            "WHERE kind = ? AND ref = ? AND status = 'open'",
            (status, now(), kind, json.dumps(ref, sort_keys=True)),
        )
        self.conn.commit()
        return cur.rowcount

    # --- account queries used by the account rules ---------------------------------
    def accounts_by_number_hash(self, number_hash: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM accounts WHERE number_hash = ?", (number_hash,)
        ).fetchall()

    def latest_statement_dates(self) -> list[sqlite3.Row]:
        """Per open account: its latest active/incomplete statement date."""
        return self.conn.execute(
            "SELECT a.account_key, a.label, a.shown_name, a.institution, "
            "MAX(s.statement_date) AS statement_date "
            "FROM v_accounts a JOIN snapshots s ON s.account_key = a.account_key "
            "WHERE a.status = 'open' AND s.status IN ('active', 'incomplete') "
            "GROUP BY a.account_key ORDER BY a.shown_name"
        ).fetchall()

    def position_fingerprint(self, account_key: str) -> list[tuple[str, int]] | None:
        """(identifier, value) pairs of the account's latest snapshot, sorted."""
        row = self.conn.execute(
            "SELECT snapshot_id FROM snapshots WHERE account_key = ? AND status IN "
            "('active','incomplete') ORDER BY statement_date DESC LIMIT 1",
            (account_key,),
        ).fetchone()
        if not row:
            return None
        rows = self.conn.execute(
            "SELECT COALESCE(symbol, cusip, description) AS k, market_value_cents AS v "
            "FROM positions WHERE snapshot_id = ?",
            (row[0],),
        ).fetchall()
        return sorted((r["k"], r["v"] or 0) for r in rows)

    # --- import files ---------------------------------------------------------------
    def get_import_file(self, file_hash: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM import_files WHERE file_hash = ?", (file_hash,)
        ).fetchone()

    def upsert_import_file(
        self, file_hash: str, filename: str, source_id: str | None, status: str, error: str | None
    ) -> None:
        self.conn.execute(
            "INSERT INTO import_files (file_hash, filename, source_id, status, error, imported_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(file_hash) DO UPDATE SET "
            "filename = excluded.filename, source_id = excluded.source_id, "
            "status = excluded.status, error = excluded.error, imported_at = excluded.imported_at",
            (file_hash, filename, source_id, status, error, now()),
        )
        self.conn.commit()

    # --- snapshots ------------------------------------------------------------------
    def get_snapshot(self, snapshot_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
        ).fetchone()

    def find_snapshot(self, account_key: str, statement_date: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM snapshots WHERE account_key = ? AND statement_date = ? "
            "AND status != 'building'",
            (account_key, statement_date),
        ).fetchone()

    def find_building(self, account_key: str, statement_date: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM snapshots WHERE account_key = ? AND statement_date = ? "
            "AND status = 'building'",
            (account_key, statement_date),
        ).fetchone()

    def finalize_snapshot(
        self, snapshot_id: int, status: str, replaces: int | None, review: tuple[str, dict] | None
    ) -> None:
        """One transaction: remove the snapshot this one replaces, set the final status, and
        add the review item that goes with it. Only now does the snapshot become visible."""
        if status not in ("active", "held", "incomplete"):
            raise ValueError(status)
        self.conn.commit()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if replaces is not None:
                self.delete_snapshot(replaces, commit=False)
            self.conn.execute(
                "UPDATE snapshots SET status = ? WHERE snapshot_id = ?", (status, snapshot_id)
            )
            if review:
                self.add_review_item(review[0], review[1], commit=False)
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def list_snapshots(self, account_key: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM snapshots WHERE account_key = ? AND status != 'building' "
            "ORDER BY statement_date",
            (account_key,),
        ).fetchall()

    def previous_snapshot(self, account_key: str, before_date: str) -> sqlite3.Row | None:
        """The newest confirmed snapshot dated before `before_date`."""
        return self.conn.execute(
            "SELECT * FROM snapshots WHERE account_key = ? AND statement_date < ? "
            "AND status IN ('active', 'incomplete') ORDER BY statement_date DESC LIMIT 1",
            (account_key, before_date),
        ).fetchone()

    def snapshot_stats(self, snapshot_id: int) -> tuple[int, int]:
        """(position count, total market value in cents)."""
        row = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(market_value_cents), 0) FROM positions "
            "WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        return int(row[0]), int(row[1])

    def close_review_items(
        self, snapshot_id: int, kind: str | None = None, status: str = "resolved"
    ) -> int:
        """Close the open review items that point at a snapshot (of one kind, if given).
        Does not commit."""
        sql = (
            "UPDATE review_items SET status = ?, resolved_at = ? "
            "WHERE status = 'open' AND json_extract(ref, '$.snapshot') = ?"
        )
        args: list = [status, now(), snapshot_id]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        return self.conn.execute(sql, args).rowcount

    def open_unclassified_for(self, key: str, value: str) -> list[str]:
        """Reasons of the open `unclassified` items whose position matches symbol, CUSIP or
        description (`key`) equal to `value`, case-insensitively."""
        if key not in ("symbol", "cusip", "description"):
            raise ValueError(key)
        rows = self.conn.execute(
            f"SELECT json_extract(r.ref, '$.reason') AS reason FROM review_items r "  # noqa: S608
            f"JOIN positions p ON p.position_id = json_extract(r.ref, '$.position') "
            f"WHERE r.kind = 'unclassified' AND r.status = 'open' "
            f"AND UPPER(TRIM(p.{key})) = UPPER(TRIM(?))",
            (value,),
        ).fetchall()
        return [r[0] for r in rows]

    def current_snapshots(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT snapshot_id, statement_date FROM v_current_snapshots ORDER BY snapshot_id"
        ).fetchall()

    def delete_snapshot(self, snapshot_id: int, commit: bool = True) -> None:
        """Delete a snapshot (cascades to positions and exposures) and close its open review
        items, so none points at a snapshot or position that no longer exists."""
        self.close_review_items(snapshot_id, status="dismissed")
        self.conn.execute("DELETE FROM snapshots WHERE snapshot_id = ?", (snapshot_id,))
        if commit:
            self.conn.commit()

    def insert_snapshot(
        self,
        account_key: str,
        statement_date: str,
        date_source: str,
        source_id: str,
        status: str,
        cash_included: bool,
        file_hash: str | None = None,
        run_id: int | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, "
            "file_hash, run_id, status, cash_included, imported_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                account_key, statement_date, date_source, source_id, file_hash, run_id,
                status, int(cash_included), now(),
            ),
        )  # fmt: skip
        return int(cur.lastrowid)

    def insert_position(self, snapshot_id: int, row: dict) -> int:
        cols = (
            "symbol", "cusip", "isin", "description", "security_type", "quantity", "price",
            "market_value_cents", "currency", "cost_basis_cents", "flag", "raw_row",
        )  # fmt: skip
        cur = self.conn.execute(
            f"INSERT INTO positions (snapshot_id, {', '.join(cols)}) "  # noqa: S608 - fixed names
            f"VALUES (?, {', '.join('?' * len(cols))})",
            (snapshot_id, *(row[c] for c in cols)),
        )
        return int(cur.lastrowid)

    def set_snapshot_status(self, snapshot_id: int, status: str) -> None:
        if status not in ("building", "active", "held", "incomplete"):
            raise ValueError(status)
        self.conn.execute(
            "UPDATE snapshots SET status = ? WHERE snapshot_id = ?", (status, snapshot_id)
        )
        self.conn.commit()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def positions_of(self, snapshot_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM positions WHERE snapshot_id = ? ORDER BY position_id", (snapshot_id,)
        ).fetchall()

    def current_positions(self) -> list[sqlite3.Row]:
        """Positions of every open account's current snapshot."""
        return self.conn.execute(
            "SELECT p.*, cs.account_key FROM positions p "
            "JOIN v_current_snapshots cs ON cs.snapshot_id = p.snapshot_id ORDER BY p.position_id"
        ).fetchall()

    # --- provider cache: securities and fund_profiles ---------------------------------
    # A miss is cached too (name NULL, security_type 'UNKNOWN'), so it is not retried every run.
    def get_security(self, security_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM securities WHERE security_id = ?", (security_id,)
        ).fetchone()

    def put_security(self, security_id: str, **fields: object) -> None:
        cols = ("figi", "ticker", "cusip", "isin", "name", "security_type", "country", "sector",
                "market_cap", "maturity_date", "provider")  # fmt: skip
        bad = set(fields) - set(cols)
        if bad:
            raise ValueError(f"unknown security fields {sorted(bad)}")
        vals = [fields.get(c) for c in cols]
        self.conn.execute(
            f"INSERT INTO securities (security_id, {', '.join(cols)}, fetched_at) "  # noqa: S608
            f"VALUES (?, {', '.join('?' * len(cols))}, ?) ON CONFLICT(security_id) DO UPDATE SET "
            + ", ".join(f"{c} = excluded.{c}" for c in (*cols, "fetched_at")),
            (security_id, *vals, now()),
        )
        self.conn.commit()

    def get_fund_profile(self, fund_ticker: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM fund_profiles WHERE fund_ticker = ?", (fund_ticker,)
        ).fetchone()

    def put_fund_profile(
        self,
        fund_ticker: str,
        name: str | None,
        category: str | None,
        asset_classes: str | None,
        sector_weightings: str | None,
        top_holdings: str | None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO fund_profiles (fund_ticker, name, category, asset_classes, "
            "sector_weightings, top_holdings, fetched_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(fund_ticker) DO UPDATE SET name = excluded.name, "
            "category = excluded.category, asset_classes = excluded.asset_classes, "
            "sector_weightings = excluded.sector_weightings, top_holdings = excluded.top_holdings, "
            "fetched_at = excluded.fetched_at",
            (fund_ticker, name, category, asset_classes, sector_weightings, top_holdings, now()),
        )
        self.conn.commit()

    # --- exposures -------------------------------------------------------------------
    def delete_exposures(self, snapshot_id: int, commit: bool = False) -> None:
        self.conn.execute("DELETE FROM exposures WHERE snapshot_id = ?", (snapshot_id,))
        if commit:
            self.conn.commit()

    def insert_exposure(self, snapshot_id: int, position_id: int, row: dict) -> None:
        cols = (
            "source_holding", "security_id", "underlying_name", "asset_class", "region",
            "market_type", "cap", "style", "sector", "bond_type", "maturity_bucket", "alt_type",
            "method", "estimate", "value_cents", "data_as_of", "note",
        )  # fmt: skip
        self.conn.execute(
            f"INSERT INTO exposures (snapshot_id, position_id, {', '.join(cols)}) "  # noqa: S608
            f"VALUES (?, ?, {', '.join('?' * len(cols))})",
            (snapshot_id, position_id, *(row.get(c) for c in cols)),
        )

    def ensure_security_row(self, security_id: str, name: str | None) -> None:
        """Exposure rows reference `securities`; make sure the row exists."""
        self.conn.execute(
            "INSERT OR IGNORE INTO securities (security_id, ticker, name) VALUES (?, ?, ?)",
            (security_id, security_id.removeprefix("TICKER:"), name),
        )

    def reconciliation_failures(self, snapshot_id: int) -> list[sqlite3.Row]:
        """Positions with a value whose exposure rows do not sum to it. Must be empty."""
        return self.conn.execute(
            "SELECT p.position_id, p.market_value_cents AS expected, "
            "COALESCE(SUM(e.value_cents), 0) AS actual "
            "FROM positions p LEFT JOIN exposures e ON e.position_id = p.position_id "
            "WHERE p.snapshot_id = ? AND p.market_value_cents IS NOT NULL "
            "GROUP BY p.position_id HAVING actual != expected",
            (snapshot_id,),
        ).fetchall()

    # --- SEC ticker map (funds) -------------------------------------------------------
    def replace_funds(self, rows: list[tuple[str, str, str, str]]) -> None:
        """Replace the ticker map. Rows are (fund_ticker, cik, series_id, class_id)."""
        ts = now()
        self.conn.execute("DELETE FROM funds")
        self.conn.executemany(
            "INSERT OR REPLACE INTO funds (fund_ticker, cik, series_id, class_id, fetched_at) "
            "VALUES (?,?,?,?,?)",
            [(*r, ts) for r in rows],
        )
        self.conn.commit()

    def get_fund(self, fund_ticker: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM funds WHERE fund_ticker = ?", (fund_ticker,)
        ).fetchone()

    def funds_fetched_at(self) -> str | None:
        r = self.conn.execute("SELECT MIN(fetched_at) FROM funds").fetchone()
        return r[0] if r else None

    # --- N-PORT filings ---------------------------------------------------------------
    def get_filing(self, series_id: str, period_date: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM fund_filings WHERE series_id = ? AND period_date = ?",
            (series_id, period_date),
        ).fetchone()

    def get_filing_by_accession(self, accession_no: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM fund_filings WHERE accession_no = ?", (accession_no,)
        ).fetchone()

    def list_filings(self, series_id: str) -> list[sqlite3.Row]:
        """Newest period first."""
        return self.conn.execute(
            "SELECT * FROM fund_filings WHERE series_id = ? ORDER BY period_date DESC",
            (series_id,),
        ).fetchall()

    def insert_filing(
        self, series_id: str, period_date: str, accession_no: str, other_weight: float | None
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO fund_filings (series_id, period_date, accession_no, "
            "other_derivatives_weight, fetched_at) VALUES (?,?,?,?,?)",
            (series_id, period_date, accession_no, other_weight, now()),
        )
        self.clear_no_filing(series_id)  # a stored filing, by any route, ends the mark
        return int(cur.lastrowid)

    # --- "SEC has no filing for this fund" marks --------------------------------------------
    def no_filing_mark(self, series_id: str) -> str | None:
        r = self.conn.execute(
            "SELECT checked_at FROM fund_no_filing WHERE series_id = ?", (series_id,)
        ).fetchone()
        return r[0] if r else None

    def mark_no_filing(self, series_id: str) -> None:
        """Remember that SEC answered, and had no usable filing, for this series."""
        self.conn.execute(
            "INSERT INTO fund_no_filing (series_id, checked_at) VALUES (?, ?) "
            "ON CONFLICT(series_id) DO UPDATE SET checked_at = excluded.checked_at",
            (series_id, now()),
        )
        self.conn.commit()

    def clear_no_filing(self, series_id: str) -> None:
        self.conn.execute("DELETE FROM fund_no_filing WHERE series_id = ?", (series_id,))

    def insert_holdings(self, filing_id: int, rows: list[dict]) -> None:
        cols = ("line_no", "security_id", "name", "cusip", "isin", "value_cents", "bucket",
                "weight", "asset_category", "issuer_category", "country", "maturity_date",
                "payoff_profile", "child_series_id")  # fmt: skip
        self.conn.executemany(
            f"INSERT INTO fund_holdings (filing_id, {', '.join(cols)}) "  # noqa: S608
            f"VALUES (?, {', '.join('?' * len(cols))})",
            [(filing_id, *(r.get(c) for c in cols)) for r in rows],
        )

    def holdings_of(self, filing_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM fund_holdings WHERE filing_id = ? ORDER BY line_no", (filing_id,)
        ).fetchall()

    # --- OpenFIGI results (identifier_map) -------------------------------------------
    def get_identifiers(self, id_type: str, values: list[str]) -> dict[str, str | None]:
        """Looked-up identifiers only. A value mapped to None was looked up and not found."""
        out: dict[str, str | None] = {}
        for i in range(0, len(values), 500):
            chunk = values[i : i + 500]
            q = ",".join("?" * len(chunk))
            for r in self.conn.execute(
                f"SELECT id_value, security_id FROM identifier_map "  # noqa: S608
                f"WHERE id_type = ? AND id_value IN ({q})",
                (id_type, *chunk),
            ):
                out[r["id_value"]] = r["security_id"]
        return out

    def put_identifier(self, id_type: str, id_value: str, security_id: str | None) -> None:
        self.conn.execute(
            "INSERT INTO identifier_map (id_type, id_value, security_id, fetched_at) "
            "VALUES (?,?,?,?) ON CONFLICT(id_type, id_value) DO UPDATE SET "
            "security_id = excluded.security_id, fetched_at = excluded.fetched_at",
            (id_type, id_value, security_id, now()),
        )

    def upsert_security_identity(self, security_id: str, **fields: object) -> None:
        """Identity columns only (figi, ticker, cusip, isin, name, security_type). Keeps any
        sector, country or market cap the data provider has already stored."""
        cols = ("figi", "ticker", "cusip", "isin", "name", "security_type")
        bad = set(fields) - set(cols)
        if bad:
            raise ValueError(f"unknown security fields {sorted(bad)}")
        vals = [fields.get(c) for c in cols]
        sets = ", ".join(f"{c} = COALESCE(excluded.{c}, securities.{c})" for c in cols)
        self.conn.execute(
            f"INSERT INTO securities (security_id, {', '.join(cols)}) "  # noqa: S608
            f"VALUES (?, {', '.join('?' * len(cols))}) "
            f"ON CONFLICT(security_id) DO UPDATE SET {sets}",
            (security_id, *vals),
        )

    def set_holding_securities(self, filing_id: int, mapping: dict[int, str | None]) -> None:
        self.conn.executemany(
            "UPDATE fund_holdings SET security_id = ? WHERE filing_id = ? AND line_no = ?",
            [(sid, filing_id, line) for line, sid in mapping.items()],
        )

    # --- reference sets ---------------------------------------------------------------
    def replace_reference_set(self, set_name: str, members: dict[str, str]) -> None:
        """members: security_id -> period date. Replaces the whole set."""
        self.conn.execute("DELETE FROM reference_sets WHERE set_name = ?", (set_name,))
        self.conn.executemany(
            "INSERT INTO reference_sets (set_name, security_id, period_date) VALUES (?,?,?)",
            [(set_name, sid, d) for sid, d in members.items()],
        )

    def reference_sets_for(self, security_ids: list[str]) -> dict[str, set[str]]:
        """security_id -> names of the sets it belongs to."""
        out: dict[str, set[str]] = {}
        for i in range(0, len(security_ids), 500):
            chunk = security_ids[i : i + 500]
            q = ",".join("?" * len(chunk))
            for r in self.conn.execute(
                f"SELECT security_id, set_name FROM reference_sets "  # noqa: S608
                f"WHERE security_id IN ({q})",
                chunk,
            ):
                out.setdefault(r["security_id"], set()).add(r["set_name"])
        return out

    def reference_set_names(self) -> dict[str, int]:
        return {
            r["set_name"]: r["n"]
            for r in self.conn.execute(
                "SELECT set_name, COUNT(*) AS n FROM reference_sets GROUP BY set_name"
            )
        }

    def reference_period(self, set_name: str) -> str | None:
        r = self.conn.execute(
            "SELECT MAX(period_date) FROM reference_sets WHERE set_name = ?", (set_name,)
        ).fetchone()
        return r[0] if r else None

    def set_min_market_cap(self, set_name: str) -> int | None:
        """Smallest known market cap among a set's members (None when none is known)."""
        r = self.conn.execute(
            "SELECT MIN(s.market_cap) FROM reference_sets r "
            "JOIN securities s ON s.security_id = r.security_id "
            "WHERE r.set_name = ? AND s.market_cap > 0",
            (set_name,),
        ).fetchone()
        return r[0] if r else None
