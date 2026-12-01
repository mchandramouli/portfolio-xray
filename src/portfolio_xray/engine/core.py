"""The engine proper: owns the database and the context; the API calls it."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from ..bundle import seed_if_empty
from ..config import ConfigError, load_config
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
        self.ready = False
        self.recovered: dict[str, int] = {}
        self._mu = threading.Lock()
        self.job = None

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
        from .job import SyncJob

        self.job = SyncJob(self)
        self.ready = True

    def build_ctx(self):
        """(Re)build the classifier and accounts, e.g. after the SEC contact changes."""
        assert self.db is not None
        if self._make_ctx is not None:
            return self._make_ctx(self.paths, self.db.repo)
        return build_context(self.paths, self.db.repo)

    def stop(self, grace: float = 15.0) -> bool:
        """End a run at its next position, then close the database. True when it ended inside
        the grace period."""
        self.ready = False
        ended = True
        if self.job is not None and self.job.running:
            ended = self.job.stop(grace)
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
                "open_review_items": count("SELECT COUNT(*) FROM review_items WHERE status='open'"),
            },
            "inbox": self.inbox_label(),
            "recovered": self.recovered,
        }

    def inbox_label(self) -> str:
        import os

        return os.environ.get("PORTFOLIO_INBOX_LABEL") or str(self.paths.inbox)
