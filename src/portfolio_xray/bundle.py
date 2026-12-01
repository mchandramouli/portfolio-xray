"""The bundled lookups: the cache tables only, in one compressed file.

`export_bundle` copies the lookup tables out of a database into a new file holding nothing
else: no account, snapshot, position, exposure, review, import or run row, no settings and no
secret. `seed_if_empty` loads it into a database that has no lookups yet, so a first run asks
the network only for what the bundle lacks. Bundled rows keep their fetch dates, so the usual
refresh rules apply to them: an entry past its age is fetched again.

The file is a gzip of a SQLite database. The format is versioned in `bundle_info`.
"""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .db.connection import connect
from .db.migrate import migrate
from .db.repo import Repo

FORMAT = 1
BUNDLE_NAME = "lookups-v1.db.gz"
DEFAULT_PATH = Path(__file__).parent / "bundled" / BUNDLE_NAME
BUNDLE_ENV = "PORTFOLIO_BUNDLE"  # a different bundle file; the container sets none


class BundleError(RuntimeError):
    pass


def bundle_path() -> Path:
    import os

    return Path(os.environ.get(BUNDLE_ENV) or DEFAULT_PATH)


def _lookup_ddl() -> list[str]:
    """CREATE statements for the lookup tables (and their indexes), from the real schema."""
    conn = sqlite3.connect(":memory:")
    migrate(conn)
    marks = ",".join("?" * len(Repo.BUNDLE_TABLES))
    rows = conn.execute(
        f"SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND "  # noqa: S608
        f"(name IN ({marks}) OR tbl_name IN ({marks})) ORDER BY type = 'index', rowid",
        [*Repo.BUNDLE_TABLES, *Repo.BUNDLE_TABLES],
    ).fetchall()
    conn.close()
    return [r[0] for r in rows]


def export_bundle(source_db: Path | str, out: Path | str) -> dict:
    """Write the bundle. Returns what it holds: rows per table and the file size."""
    source_db, out = Path(source_db), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "lookups.db"
        dest = sqlite3.connect(raw)
        for ddl in _lookup_ddl():
            dest.execute(ddl)
        dest.execute("CREATE TABLE bundle_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        dest.commit()
        counts = {}
        dest.execute("ATTACH DATABASE ? AS src", (str(source_db),))  # only SELECTed from
        have = {r[0] for r in dest.execute("SELECT name FROM src.sqlite_master")}
        missing = [t for t in Repo.BUNDLE_TABLES if t not in have]
        if missing:
            raise BundleError(f"the source database has no table(s): {', '.join(missing)}")
        for t in Repo.BUNDLE_TABLES:
            cols = [r[1] for r in dest.execute(f"PRAGMA main.table_info({t})")]
            theirs = {r[1] for r in dest.execute(f"PRAGMA src.table_info({t})")}
            use = ", ".join(c for c in cols if c in theirs)
            dest.execute(f"INSERT INTO main.{t} ({use}) SELECT {use} FROM src.{t}")  # noqa: S608
            counts[t] = dest.execute(f"SELECT COUNT(*) FROM main.{t}").fetchone()[0]  # noqa: S608
        dest.commit()
        dest.execute("DETACH DATABASE src")
        info = {"format": FORMAT, "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "rows": json.dumps(counts)}  # fmt: skip
        dest.executemany("INSERT INTO bundle_info VALUES (?,?)", info.items())
        dest.commit()
        dest.execute("VACUUM")
        dest.close()
        tmp = out.with_name(out.name + ".tmp")
        with open(raw, "rb") as f, gzip.GzipFile(tmp, "wb", compresslevel=9, mtime=0) as g:
            shutil.copyfileobj(f, g)
        tmp.replace(out)
    return {"rows": counts, "bytes": out.stat().st_size}


def read_info(bundle: Path | str) -> dict:
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "b.db"
        _gunzip(Path(bundle), raw)
        c = sqlite3.connect(f"file:{raw}?mode=ro", uri=True)
        try:
            info = dict(c.execute("SELECT key, value FROM bundle_info"))
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        finally:
            c.close()
    return {**info, "tables": sorted(tables)}


def _gunzip(src: Path, dest: Path) -> None:
    with gzip.open(src, "rb") as f, open(dest, "wb") as out:
        shutil.copyfileobj(f, out)


def seed_if_empty(repo: Repo, bundle: Path | str | None = None) -> dict[str, int] | None:
    """Load the bundle into a database with no lookups. Returns rows loaded, or None when it
    did nothing (a database that already has lookups, or no bundle file). Never overwrites."""
    path = Path(bundle) if bundle else bundle_path()
    if not path.exists() or not repo.is_empty_of_lookups():
        return None
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "b.db"
        _gunzip(path, raw)
        check = sqlite3.connect(f"file:{raw}?mode=ro", uri=True)
        try:
            fmt = check.execute("SELECT value FROM bundle_info WHERE key='format'").fetchone()
        finally:
            check.close()
        if not fmt or int(fmt[0]) != FORMAT:
            raise BundleError("the bundle is in a format this version does not read")
        return repo.copy_lookup_tables(raw)


__all__ = ["export_bundle", "seed_if_empty", "read_info", "bundle_path", "BundleError", "connect"]
