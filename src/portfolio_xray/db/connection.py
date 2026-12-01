from __future__ import annotations

import sqlite3
from pathlib import Path


def connect(path: str | Path, *, shared: bool = False) -> sqlite3.Connection:
    """Open the database with foreign keys on and rows addressable by name."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=not shared)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        # The web app reads while a sync writes: readers must not block the writer
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn
