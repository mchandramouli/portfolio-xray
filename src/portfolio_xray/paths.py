"""Where everything lives. One data folder; the inbox may be a separate mounted folder.

    <data>/portfolio.db  config/  secrets/  reports/  backups/
    <data>/inbox/  processed/  failed/        (default)
    $PORTFOLIO_INBOX_DIR  and its siblings processed/ failed/   (when set)

`ensure()` creates what is missing and changes nothing that exists.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

INBOX_ENV = "PORTFOLIO_INBOX_DIR"


@dataclass(frozen=True)
class DataPaths:
    root: Path
    inbox: Path

    @classmethod
    def for_root(cls, root: Path | str | None, inbox: Path | str | None = None) -> DataPaths:
        root = Path(root or "data")
        chosen = inbox or os.environ.get(INBOX_ENV) or root / "inbox"
        return cls(root, Path(chosen))

    @property
    def db(self) -> Path:
        return self.root / "portfolio.db"

    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.yaml"

    @property
    def overrides_file(self) -> Path:
        return self.config_dir / "overrides.yaml"

    @property
    def filters_file(self) -> Path:
        return self.config_dir / "filters.yaml"

    @property
    def projection_file(self) -> Path:
        return self.config_dir / "projection.yaml"

    @property
    def secrets_dir(self) -> Path:
        return self.root / "secrets"

    @property
    def processed(self) -> Path:
        return self.inbox.parent / "processed"

    @property
    def failed(self) -> Path:
        return self.inbox.parent / "failed"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    def ensure(self) -> list[Path]:
        """Create the folders that are missing; returns the ones it made."""
        made = []
        for d in (
            self.root, self.config_dir, self.secrets_dir, self.inbox, self.processed,
            self.failed, self.reports, self.backups,
        ):  # fmt: skip
            if not d.exists():
                d.mkdir(parents=True, exist_ok=True)
                made.append(d)
        self.tighten()
        return made

    def tighten(self) -> None:
        """Owner-only: the data folder and the folders the app owns are 0700; the database (and
        its WAL files), reports, logs and backups are 0600. Set here, never left to a umask. The
        statements folder is the user's own and is left as it is."""
        owned = (self.root, self.config_dir, self.secrets_dir, self.reports, self.backups)
        for d in owned:
            if d.is_dir() and (d.stat().st_mode & 0o077):
                d.chmod(0o700)
        for pattern_dir, patterns in (
            (self.root, ("portfolio.db", "portfolio.db-wal", "portfolio.db-shm", "sync.lock")),
            (self.reports, ("*",)),
            (self.backups, ("*",)),
            (self.config_dir, ("*",)),
        ):
            if not pattern_dir.is_dir():
                continue
            for pat in patterns:
                for f in pattern_dir.glob(pat):
                    if f.is_file() and (f.stat().st_mode & 0o077):
                        f.chmod(0o600)
