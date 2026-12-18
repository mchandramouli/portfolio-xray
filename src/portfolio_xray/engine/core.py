"""The engine proper: owns the database and the context; the API calls it."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from ..bundle import seed_if_empty
from ..config import ConfigError, load_config
from ..db.repo import Repo
from ..paths import DataPaths
from ..secrets import SecretStore
from .context import build_context
from .db import EngineDb


class NotReady(RuntimeError):
    pass


class Engine:
    def __init__(self, paths: DataPaths, make_ctx: Callable[..., Any] | None = None):
        self.paths = paths
        self._make_ctx = make_ctx
        self.db: EngineDb | None = None
        self.ctx = None
        self.write_ctx = None  # the page's saves use their own classifier, not the run's
        self.ready = False
        self.recovered: dict[str, int] = {}
        self._mu = threading.Lock()
        self.job = None
        self.writes = None

    # --- lifecycle -------------------------------------------------------------------
    def start(self) -> None:
        """Open the database (the port is already ours), seed it, set permissions, recover."""
        self.paths.ensure()
        self.db = EngineDb(self.paths.db)
        with self.db.write() as repo:
            seed_if_empty(repo)
            self.recovered = repo.recover_on_start()
        self.paths.tighten()
        self.ctx = self.build_ctx()
        self.write_ctx = self.build_ctx()
        from .job import SyncJob

        self.job = SyncJob(self)
        from .writes import Writes

        self.writes = Writes(self)
        self.writes.prune_filters()  # a filter whose accounts are gone is deleted at start
        self.ready = True

    def build_ctx(self):
        """(Re)build the classifier and accounts, e.g. after the SEC contact changes."""
        assert self.db is not None
        if self._make_ctx is not None:
            return self._make_ctx(self.paths, self.db.repo)
        return build_context(self.paths, self.db.repo)

    def rebuild_context(self) -> None:
        """Rebuild the classifier after a setting changed (the SEC contact turns look-through
        on; an OpenFIGI key speeds it up). Not while a run is using the old one."""
        self.write_ctx = self.build_ctx()  # saves from the page never share the run's classifier
        # the run's own context is rebuilt from disk when the next run starts

    def forget(self) -> None:
        """After a purge the engine holds nothing from before: the last run's summary and
        progress, and both classifiers with whatever they cached."""
        from ..progress import MemorySink

        self.job.sink = MemorySink()
        self.job.last_error_type = None
        self.ctx = self.build_ctx()
        self.write_ctx = self.build_ctx()

    def _force_end_run(self) -> bool:
        """The grace period ran out and the run is still going (it is inside one long step).

        The engine is about to exit, so this settles the record first: interrupt whatever SQL
        the run is executing, give it a moment to leave, and if it has not, roll back its open
        transaction and write the run as interrupted and delete the snapshot being built, on
        the raw connection (the run holds the in-process write lock, which is why the guarded
        one cannot be used). The run's thread is a daemon, so it does not keep the process
        alive; if it ever woke it would find its snapshot gone and stop at its next check.
        Returns False: the run is not out, and the database is left open for the exit."""
        job = self.job
        raw = self.db.conn._conn
        try:
            raw.interrupt()
        except Exception:
            pass
        job.join(2.0)
        if not job.running:
            return True
        try:
            raw.rollback()
            run_id = job.sink.run_id
            if run_id:
                Repo(raw).abort_run(int(run_id), "interrupted")
        except Exception:
            pass  # the next start's recovery does the same
        job.sink.run_finished("interrupted", {})
        return False

    def stop(self, grace: float = 15.0) -> bool:
        """End a run at its next position, then close the database. True when it ended inside
        the grace period."""
        self.ready = False
        ended = True
        if self.job is not None and self.job.running:
            ended = self.job.stop(grace)
            if not ended:
                ended = self._force_end_run()
        if self.db is not None and ended:
            self.db.close()
            self.db = None
        return ended

    # --- state -----------------------------------------------------------------------
    def state(self) -> dict:
        if not self.ready or self.db is None:
            raise NotReady("The engine is starting.")
        r = self.db.reader()
        try:
            contact = bool(load_config(self.paths.config_file).sec_contact())
        except ConfigError:
            contact = False
        key = bool(SecretStore(self.paths.root).openfigi_key())
        count = lambda sql: r.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "contact_set": contact,
            "openfigi_key_set": key,
            "counts": {
                "accounts": count("SELECT COUNT(*) FROM accounts WHERE status = 'open'"),
                "current_snapshots": count("SELECT COUNT(*) FROM v_current_snapshots"),
                "current_positions": count(
                    "SELECT COUNT(*) FROM positions WHERE snapshot_id IN "
                    "(SELECT snapshot_id FROM v_current_snapshots)"
                ),
                "open_review_items": count("SELECT COUNT(*) FROM review_items WHERE status='open'"),
            },
            "inbox": self.inbox_label(),
            "recovered": self.recovered,
        }

    # --- reads (a read connection per thread; never waits for a writer) -----------------
    def read(self):
        if not self.ready or self.db is None:
            raise NotReady("The engine is starting.")
        return self.db.reader()

    def inbox(self) -> list[dict]:
        """The files waiting in the inbox: name, size and detected brokerage. Reads and hashes
        the folder; changes nothing. A clear path never leaves the engine."""
        from ..progress import mask_name
        from ..sync import scan_inbox

        return [
            {"name": mask_name(f.name), "size_bytes": f.size, "source_id": f.source_id}
            for f in scan_inbox(self.paths)
        ]

    def thresholds(self) -> tuple[int, int]:
        from ..config import ConfigError, load_config

        try:
            cfg = load_config(self.paths.config_file)
        except ConfigError:
            cfg = load_config(None)
        return cfg.stale_account_days, cfg.mixed_dates_days

    def inbox_label(self) -> str:
        import os

        return os.environ.get("PORTFOLIO_INBOX_LABEL") or str(self.paths.inbox)
