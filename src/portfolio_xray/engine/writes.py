"""Everything the page may change. Each call is one write transaction in the engine, taken in
its turn behind the in-process write lock, so a save during a sync waits for the sync's current
transaction and no longer. Errors are plain sentences with no values in them.

None of these fetch or process a statement. Naming a waiting file only records the name; the
next sync reads it.
"""

from __future__ import annotations

import json

from .. import settings, snapshots
from ..accounts import ACCOUNT_TYPES, Accounts
from ..classifying import holding_key, rebuild_all, save_and_reclassify
from ..config import ConfigError, load_config
from ..secrets import SecretStore


class ActionError(ValueError):
    """A refusal with a message fit to show the user."""


class Writes:
    def __init__(self, engine):
        self.e = engine

    @property
    def paths(self):
        return self.e.paths

    def _accounts(self, repo) -> Accounts:
        return Accounts(repo, SecretStore(self.paths.root), load_config(self.paths.config_file))

    # --- settings ---------------------------------------------------------------------
    def save_contact(self, contact: str) -> None:
        try:
            settings.save_sec_contact(self.paths, contact)
        except ConfigError as e:
            raise ActionError(str(e)) from None
        self.e.rebuild_context()  # look-through turns on for the next run

    def save_key(self, key: str) -> str:
        try:
            where = settings.save_openfigi_key(self.paths, key)
        except ConfigError as e:
            raise ActionError(str(e)) from None
        self.e.rebuild_context()
        return where

    def clear_key(self) -> None:
        settings.clear_openfigi_key(self.paths)
        self.e.rebuild_context()

    # --- accounts ---------------------------------------------------------------------
    def name_account(self, account_key: str, name: str) -> None:
        with self.e.db.write() as repo:
            try:
                self._accounts(repo).rename(account_key, name)
            except (ValueError, LookupError) as e:
                raise ActionError(str(e)) from None

    def set_account_type(self, account_key: str, account_type: str) -> None:
        if account_type not in ACCOUNT_TYPES:
            raise ActionError(f"The account type must be one of: {', '.join(ACCOUNT_TYPES)}.")
        with self.e.db.write() as repo:
            try:
                self._accounts(repo).set_type(account_key, account_type)
            except LookupError as e:
                raise ActionError(str(e)) from None

    def name_waiting_file(self, file_hash: str, name: str) -> None:
        name = " ".join(name.split())
        if not name:
            raise ActionError("Enter a name for the account.")
        with self.e.db.write() as repo:
            repo.set_file_account_name(file_hash, name)

    # --- review -----------------------------------------------------------------------
    def confirm_held(self, snapshot_id: int) -> None:
        with self.e.db.write() as repo:
            try:
                snapshots.confirm_held(repo, snapshot_id)
            except LookupError:
                raise ActionError("That statement is no longer held.") from None

    def discard_held(self, snapshot_id: int) -> None:
        with self.e.db.write() as repo:
            try:
                snapshots.reject_held(repo, snapshot_id)
            except LookupError:
                raise ActionError("That statement is no longer held.") from None

    def dismiss_item(self, item_id: int) -> None:
        with self.e.db.write() as repo:
            if not repo.set_review_status(item_id, "dismissed"):
                raise ActionError("That item no longer exists.")

    # --- classification ---------------------------------------------------------------
    def classify(
        self,
        symbol: str | None,
        cusip: str | None,
        description: str | None,
        *,
        proxy: str | None,
        rows: list[dict] | None,
        status: str,
    ) -> dict:
        if bool(proxy) == bool(rows):
            raise ActionError("Give a proxy ticker, or at least one row with an asset class.")
        if status not in ("confirmed", "estimate"):
            raise ActionError("The status must be confirmed or estimate.")
        if not (symbol or cusip or description):
            raise ActionError("Say which holding to classify.")
        key, value = holding_key(symbol, cusip, description or "")
        ctx = self.e.ctx
        with self.e.db.write() as repo:
            try:
                res = save_and_reclassify(
                    repo, ctx.classifier, self.paths.overrides_file, key, value,
                    proxy=proxy or None, rows=rows or [], status=status,
                )  # fmt: skip
            except ConfigError as e:
                raise ActionError(f"Not saved: {e}") from None
        return {
            "saved": value, "snapshots": res.snapshots,
            "still_unclassified": res.still_unclassified, "reason": res.reason,
        }  # fmt: skip

    # --- maintenance ------------------------------------------------------------------
    def backup(self) -> str:
        from ..sync import KEEP_BACKUPS, backup_database

        with self.e.db.write():
            return backup_database(self.e.ctx, keep=KEEP_BACKUPS).name

    def rebuild(self) -> dict:
        with self.e.db.write() as repo:
            return rebuild_all(repo, self.e.ctx.classifier)


__all__ = ["Writes", "ActionError", "json"]
