"""The engine's database access: reads at any time, one write transaction at a time.

The engine is the only process that opens the database, so ordering writes is a matter for this
process alone. It does not rely on file locks (some mounts do not enforce them).

* **Writes** share one connection. A write transaction runs from its first changing statement
  to its commit or rollback, and holds `WriteLock` for that long, so two transactions never
  overlap, whichever threads they come from. The lock is fair (first come, first served), so a
  save from the page waits for the sync's current short transaction and no longer.
* **Reads** use their own read-only connections (one per thread). In WAL mode they see the
  last committed state and never wait for a writer, so they never see a half-built snapshot.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..db.connection import connect
from ..db.migrate import migrate
from ..db.repo import Repo


class WriteLock:
    """A fair, reentrant lock. Waiters are served in the order they arrived."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._owner: int | None = None
        self._count = 0
        self._queue: deque[object] = deque()

    def owner(self) -> int | None:
        return self._owner

    def held_by_me(self) -> bool:
        return self._owner == threading.get_ident()

    def acquire(self, timeout: float | None = None) -> bool:
        me = threading.get_ident()
        with self._cond:
            if self._owner == me:
                self._count += 1
                return True
            ticket = object()
            self._queue.append(ticket)
            try:
                ok = self._cond.wait_for(
                    lambda: self._owner is None and self._queue[0] is ticket, timeout
                )
                if ok:
                    self._owner, self._count = me, 1
                return ok
            finally:
                self._queue.remove(ticket)
                self._cond.notify_all()

    def release(self) -> None:
        with self._cond:
            if self._owner != threading.get_ident():
                raise RuntimeError("the write lock is not held by this thread")
            self._count -= 1
            if self._count == 0:
                self._owner = None
                self._cond.notify_all()


_WRITES = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE|BEGIN|CREATE|DROP|ALTER|VACUUM)\b", re.I)


class GuardedConnection:
    """A connection whose write transactions hold the write lock from start to end.

    Taking the lock happens on the first changing statement, so code written for a plain
    connection (the importer, the repo) is ordered without change. A commit or rollback by a
    thread that is not the lock's owner does nothing: it has no transaction of its own, and it
    must not end somebody else's."""

    def __init__(self, conn: sqlite3.Connection, lock: WriteLock):
        self._conn, self._lock, self._implicit = conn, lock, False

    def _before_write(self) -> None:
        if not self._lock.held_by_me():
            self._lock.acquire()
            self._implicit = True

    def _end(self, finish) -> None:
        owner = self._lock.owner()
        if owner is not None and not self._lock.held_by_me():
            return
        finish()
        if self._implicit and self._lock.held_by_me():
            self._implicit = False
            self._lock.release()

    def execute(self, sql: str, *args):
        if _WRITES.match(sql):
            self._before_write()
        return self._conn.execute(sql, *args)

    def executemany(self, sql: str, *args):
        if _WRITES.match(sql):
            self._before_write()
        return self._conn.executemany(sql, *args)

    def commit(self) -> None:
        self._end(self._conn.commit)

    def rollback(self) -> None:
        self._end(self._conn.rollback)

    def __getattr__(self, name: str):  # in_transaction, backup, close, serialize, ...
        return getattr(self._conn, name)


class EngineDb:
    """The engine's database. Open it once; use `repo` for writes and `read()` for reads."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.lock = WriteLock()
        raw = connect(self.path, shared=True)
        migrate(raw)
        self.conn = GuardedConnection(raw, self.lock)
        self.repo = Repo(self.conn)  # type: ignore[arg-type]
        self._local = threading.local()
        self._readers: list[sqlite3.Connection] = []
        self._readers_mu = threading.Lock()

    @contextmanager
    def write(self) -> Iterator[Repo]:
        """One write transaction: waits its turn, commits on success, rolls back on error."""
        self.lock.acquire()
        try:
            yield self.repo
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self.lock.release()

    def reader(self) -> sqlite3.Connection:
        """This thread's read-only connection."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                f"file:{self.path.resolve()}?mode=ro", uri=True, timeout=30,
                check_same_thread=False,
            )  # fmt: skip
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            self._local.conn = conn
            with self._readers_mu:
                self._readers.append(conn)
        return conn

    def close(self) -> None:
        with self._readers_mu:
            for c in self._readers:
                try:
                    c.close()
                except sqlite3.Error:
                    pass
            self._readers.clear()
        self.conn.commit()
        self.conn.close()
