import sqlite3

import pytest

from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import available, migrate
from portfolio_xray.db.repo import Repo

PHASE1 = {
    "accounts", "import_files", "snapshots", "positions", "securities", "fund_profiles",
    "exposures", "review_items", "sync_runs", "v_current_exposures", "v_current_snapshots",
}  # fmt: skip


def test_fresh_database_migrates():
    conn = connect(":memory:")
    assert migrate(conn) == [1]
    repo = Repo(conn)
    assert PHASE1 <= repo.tables()


def test_migrate_twice_is_noop():
    conn = connect(":memory:")
    migrate(conn)
    assert migrate(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1


def test_failed_migration_rolls_back(tmp_path):
    (tmp_path / "0001_a.sql").write_text("CREATE TABLE a (x INTEGER);")
    (tmp_path / "0002_b.sql").write_text("CREATE TABLE b (x INTEGER); SELECT nope FROM missing;")
    conn = connect(":memory:")
    with pytest.raises(sqlite3.Error):
        migrate(conn, tmp_path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "a" in names and "b" not in names
    assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations")] == [1]


def test_bad_migration_name_rejected(tmp_path):
    (tmp_path / "init.sql").write_text("")
    with pytest.raises(ValueError):
        available(tmp_path)


def test_migrations_are_numbered_contiguously():
    assert [v for v, _ in available()] == list(range(1, len(available()) + 1))


def test_foreign_keys_enforced():
    repo = Repo.open(":memory:")
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute(
            "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, status, "
            "imported_at) VALUES ('nope','2026-01-01','file','x','active','t')"
        )


def test_account_roundtrip_and_update():
    repo = Repo.open(":memory:")
    repo.insert_account("k1", "fidelity", "Fidelity …1234", "fidelity")
    assert repo.get_account("k1")["account_type"] is None
    repo.update_account("k1", account_type="401k")
    assert repo.get_account("k1")["account_type"] == "401k"
    with pytest.raises(ValueError):
        repo.update_account("k1", institution="x")
    assert repo.get_account("zzz") is None


def _snap(repo, key, date, status="active"):
    cur = repo.conn.execute(
        "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, status, "
        "imported_at) VALUES (?,?,?,?,?, 't')",
        (key, date, "file", "x", status),
    )
    sid = cur.lastrowid
    pid = repo.conn.execute(
        "INSERT INTO positions (snapshot_id, description, market_value_cents, raw_row) "
        "VALUES (?, 'p', 100, '{}')",
        (sid,),
    ).lastrowid
    repo.conn.execute(
        "INSERT INTO exposures (snapshot_id, position_id, source_holding, underlying_name, "
        "asset_class, method, value_cents) VALUES (?,?, 'p','p','Cash','heuristic',100)",
        (sid, pid),
    )
    return sid


def test_current_view_picks_latest_statement_not_latest_import():
    repo = Repo.open(":memory:")
    repo.insert_account("k1", "fidelity", "F", "fidelity", "401k")
    _snap(repo, "k1", "2026-10-31")
    newest = _snap(repo, "k1", "2026-11-29")
    _snap(repo, "k1", "2026-09-30")  # imported last, older statement
    rows = repo.conn.execute("SELECT DISTINCT snapshot_id FROM v_current_exposures").fetchall()
    assert [r[0] for r in rows] == [newest]
    row = repo.conn.execute("SELECT * FROM v_current_exposures").fetchone()
    assert (row["account_type"], row["institution"], row["statement_date"]) == (
        "401k", "fidelity", "2026-11-29",
    )  # fmt: skip


def test_current_view_skips_held_and_closed():
    repo = Repo.open(":memory:")
    repo.insert_account("k1", "f", "F", "f")
    repo.insert_account("k2", "f", "G", "f")
    ok = _snap(repo, "k1", "2026-10-31")
    _snap(repo, "k1", "2026-11-29", status="held")
    _snap(repo, "k2", "2026-11-29")
    repo.update_account("k2", status="closed")
    rows = repo.conn.execute("SELECT DISTINCT snapshot_id FROM v_current_exposures").fetchall()
    assert [r[0] for r in rows] == [ok]


PHASE2 = {"funds", "fund_filings", "fund_holdings", "identifier_map", "reference_sets"}


def test_phase2_tables_exist_and_migrate_twice_is_noop():
    conn = connect(":memory:")
    migrate(conn)
    assert PHASE2 <= Repo(conn).tables()
    assert migrate(conn) == []


def test_filing_period_unique_and_holdings_cascade():
    conn = connect(":memory:")
    migrate(conn)
    ins = (
        "INSERT INTO fund_filings (series_id, period_date, accession_no, fetched_at) "
        "VALUES (?,?,?,?)"
    )
    conn.execute(ins, ("S1", "2026-06-30", "a", "t"))
    conn.execute(ins, ("S1", "2026-09-30", "b", "t"))  # a new period is kept, not overwritten
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("S1", "2026-09-30", "c", "t"))
    fid = conn.execute("SELECT filing_id FROM fund_filings WHERE accession_no='a'").fetchone()[0]
    conn.execute(
        "INSERT INTO fund_holdings (filing_id, line_no, name, value_cents, bucket) "
        "VALUES (?,?,?,?,?)",
        (fid, 1, "X", 100, "included"),
    )
    conn.execute("DELETE FROM fund_filings WHERE filing_id=?", (fid,))
    assert conn.execute("SELECT COUNT(*) FROM fund_holdings").fetchone()[0] == 0
