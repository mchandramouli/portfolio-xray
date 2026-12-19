"""Everything the page may change. Each call is one write transaction in the engine, taken in
its turn behind the in-process write lock, so a save during a sync waits for the sync's current
transaction and no longer. Errors are plain sentences with no values in them.

None of these fetch or process a statement. Naming a waiting file only records the name; the
next sync reads it.
"""

from __future__ import annotations

import json
import threading

from .. import saved_filters, settings, snapshots
from ..accounts import ACCOUNT_TYPES, Accounts
from ..classifying import holding_key, rebuild_all, remove_and_reclassify, save_and_reclassify
from ..config import ConfigError, load_config
from ..projection import plan as plan_file
from ..secrets import SecretStore
from . import queries as q


class ActionError(ValueError):
    """A refusal with a message fit to show the user."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Writes:
    def __init__(self, engine):
        self.e = engine
        self._filters_mu = threading.Lock()  # filters.yaml is rewritten whole
        self._projection_mu = threading.Lock()  # so is projection.yaml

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
        self.prune_filters()  # the last account of a type may have just left it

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
        self.prune_filters()

    def dismiss_item(self, item_id: int) -> dict:
        """Dismiss an item. For a held statement this discards it."""
        return self._act(item_id, "dismissed")

    def resolve_item(self, item_id: int) -> dict:
        """Mark an item done. For a held statement this confirms the drop is real."""
        return self._act(item_id, "resolved")

    def _act(self, item_id: int, status: str) -> dict:
        with self.e.db.write() as repo:
            rows = [r for r in repo.list_review_items(None) if r["item_id"] == item_id]
            if not rows:
                raise ActionError("That item no longer exists.")
            item = rows[0]
            if item["kind"] == "drop_guard" and item["status"] == "open":
                snap = json.loads(item["ref"])["snapshot"]
                try:
                    if status == "resolved":
                        snapshots.confirm_held(repo, snap)
                        return {"action": "confirmed", "snapshot": snap}
                    snapshots.reject_held(repo, snap)
                    return {"action": "discarded", "snapshot": snap}
                except LookupError:
                    raise ActionError("That statement is no longer held.") from None
            repo.set_review_status(item_id, status)
            return {"action": status, "item": item_id}

    def close_account(self, account_key: str, on: str | None) -> None:
        from datetime import date

        try:
            when = date.fromisoformat(on) if on else None
        except ValueError:
            raise ActionError("The date must be YYYY-MM-DD.") from None
        with self.e.db.write() as repo:
            try:
                self._accounts(repo).close(account_key, when)
            except LookupError as e:
                raise ActionError(str(e)) from None
        self.prune_filters()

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
        ctx = self.e.write_ctx  # never the run's own classifier: it is not safe to share
        ctx.classifier.new_run()  # no memory of an earlier failure (say, a save made offline)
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

    def remove_classification(self, key: str, value: str) -> dict:
        """Take one saved classification out of overrides.yaml and rebuild the current snapshots
        in the same write: the holding it covered is Unclassified again."""
        if key not in ("symbol", "cusip", "description") or not value.strip():
            raise ActionError("Say which saved classification to remove.")
        ctx = self.e.write_ctx
        ctx.classifier.new_run()
        with self.e.db.write() as repo:
            try:
                n = remove_and_reclassify(
                    repo, ctx.classifier, self.paths.overrides_file, key, value
                )
            except ConfigError as e:
                raise ActionError(f"Not removed: {e}") from None
        if n is None:
            raise ActionError("There is no saved classification for that holding.")
        return {"removed": value.strip(), "snapshots": n}

    # --- named filters ----------------------------------------------------------------
    def save_filter(self, body) -> dict:
        try:
            flt = saved_filters.clean_filter(
                body.name, body.accounts, body.account_types, body.institutions
            )
            with self._filters_mu:
                saved_filters.save(self.paths.filters_file, flt)
        except saved_filters.FilterError as e:
            raise ActionError(str(e)) from None
        return {"saved": flt["name"]}

    def prune_filters(self) -> int:
        """Delete the saved filters that select nothing now (every box that names something has
        nothing left). Called after each change that can end an account's place in the view, and
        when the engine starts. Not when there are no accounts at all (a purge, or before the
        first import): a purge leaves the file as it is."""
        try:
            conn = self.e.db.reader()
            options = q.filter_options(conn)
            if not options and not q.has_accounts(conn):
                return 0
            with self._filters_mu:
                return saved_filters.prune(self.paths.filters_file, options)
        except (saved_filters.FilterError, OSError):
            return 0  # an unreadable file is reported by the read that shows it

    def delete_filter(self, name: str) -> dict:
        try:
            with self._filters_mu:
                gone = saved_filters.delete(self.paths.filters_file, name.strip())
        except saved_filters.FilterError as e:
            raise ActionError(str(e)) from None
        if not gone:
            raise ActionError("There is no saved filter with that name.")
        return {"deleted": name.strip()}

    # --- retirement projection ---------------------------------------------------------
    def _plan_write(self, fn, *args) -> None:
        """Read the file, then write it, under one lock. A file that cannot be read is refused
        and left byte for byte as it was."""
        try:
            with self._projection_mu:
                fn(self.paths.projection_file, *args)
        except plan_file.NotFound as e:
            raise ActionError(str(e), 404) from None
        except plan_file.PlanError as e:
            raise ActionError(str(e)) from None
        except OSError:
            raise ActionError("The plan could not be saved.") from None

    def save_plan(self, plan) -> None:
        """A run's plan becomes the working copy; named plans are never touched."""
        self._plan_write(plan_file.save, plan)

    def save_named_plan(self, name: str, plan) -> None:
        self._plan_write(plan_file.save_named, name, plan)

    def delete_named_plan(self, name: str) -> None:
        self._plan_write(plan_file.delete_named, name)

    # --- maintenance ------------------------------------------------------------------
    def purge(self, overrides: bool) -> dict:
        """Empty everything about the user's holdings. One write; refused while a run is going
        (nothing is deleted). No backup is taken first: it would keep the data. Statement files,
        the settings file, the secrets and the account-matching key are not touched. Counts only
        in the answer."""
        from .job import Busy

        job = self.e.job
        if job.sink.status in ("done", "failed", "interrupted"):
            job.join(15)  # a run that has said it is over may still be writing its backup copy
        try:
            with job.exclusive(), self.e.db.write() as repo:
                tables = repo.purge_user_data()
                repo.erase_free_space()
                files = self._delete_app_files()
                gone = False
                if overrides and self.paths.overrides_file.exists():
                    self.paths.overrides_file.unlink()
                    gone = True
                self.e.forget()
        except Busy as e:
            raise ActionError(str(e)) from None
        return {"tables_emptied": tables, "files_deleted": files, "overrides_deleted": gone}

    def _delete_app_files(self) -> int:
        """The app's backups and run reports hold the same data as the database. The app writes
        no log file (its messages go to the terminal and carry no values)."""
        n = 0
        for folder in (self.paths.backups, self.paths.reports):
            if folder.is_dir():
                for f in folder.rglob("*"):
                    if f.is_file() or f.is_symlink():
                        f.unlink()
                        n += 1
        return n

    def backup(self) -> str:
        from ..sync import KEEP_BACKUPS, backup_database

        # from a read connection: it copies the last committed state and never waits for a run
        return backup_database(self.e.write_ctx, keep=KEEP_BACKUPS, source=self.e.db.reader()).name

    def rebuild(self) -> dict:
        """Recompute every stored snapshot. Long, and it uses the classifier: not while a run
        is going. Each snapshot is its own transaction, so a save waits for one, not all."""
        from .job import Busy

        try:
            with self.e.job.exclusive():
                self.e.write_ctx.classifier.new_run()
                return rebuild_all(self.e.db.repo, self.e.write_ctx.classifier)
        except Busy as e:
            raise ActionError(str(e)) from None

    def import_file(self, path: str, *, as_of: str | None, account_name: str | None, force: bool):
        """Import one statement by path (the command line's `import`). Not while a run is going."""
        from datetime import date
        from pathlib import Path

        from ..importer import import_file
        from .job import Busy

        p = Path(path)
        if not p.is_file():
            raise ActionError("That file does not exist.")
        try:
            when = date.fromisoformat(as_of) if as_of else None
        except ValueError:
            raise ActionError("--as-of must be YYYY-MM-DD.") from None
        ctx = self.e.write_ctx
        try:
            with self.e.job.exclusive():
                ctx.classifier.new_run()
                rep = import_file(
                    self.e.db.repo, ctx.accounts, ctx.classifier, p,
                    as_of=when, account_name=account_name, force=force,
                )  # fmt: skip
                warnings = ctx.accounts.warnings()
                open_items = len(self.e.db.repo.list_review_items("open"))
        except Busy as e:
            raise ActionError(str(e)) from None
        from ..progress import mask_name

        return {
            "path": mask_name(rep.path), "status": rep.status, "detail": rep.detail,
            "snapshots": rep.snapshots, "open_review_items": open_items, "warnings": warnings,
            "provider_errors": len(getattr(ctx.classifier.provider, "errors", [])),
        }  # fmt: skip


__all__ = ["Writes", "ActionError", "json"]
