"""What the web app may change. Each call opens its own short-lived writable connection.

The UI reads through `ui/queries.py` and writes only through here (and `classifying.py`). None
of these fetch or process a statement: naming a file's account only records the name, which the
next sync reads. Errors are plain sentences with no values in them.
"""

from __future__ import annotations

from contextlib import contextmanager

from . import settings, snapshots
from .accounts import ACCOUNT_TYPES, Accounts
from .config import ConfigError, load_config
from .db.repo import Repo
from .paths import DataPaths
from .secrets import SecretStore


class ActionError(ValueError):
    """A refusal with a message fit to show the user."""


@contextmanager
def _repo(paths: DataPaths):
    repo = Repo.open(paths.db)
    try:
        yield repo
    finally:
        repo.close()


def _accounts(repo: Repo, paths: DataPaths) -> Accounts:
    cfg = load_config(paths.config_file)
    return Accounts(repo, SecretStore(paths.root), cfg)


# --- settings ------------------------------------------------------------------------------
def save_sec_contact(paths: DataPaths, contact: str) -> None:
    try:
        settings.save_sec_contact(paths, contact)
    except ConfigError as e:
        raise ActionError(str(e)) from None


def save_openfigi_key(paths: DataPaths, key: str) -> str:
    try:
        return settings.save_openfigi_key(paths, key)
    except ConfigError as e:
        raise ActionError(str(e)) from None


def clear_openfigi_key(paths: DataPaths) -> None:
    settings.clear_openfigi_key(paths)


# --- accounts ------------------------------------------------------------------------------
def name_account(paths: DataPaths, account_key: str, name: str) -> None:
    with _repo(paths) as repo:
        try:
            _accounts(repo, paths).rename(account_key, name)
        except (ValueError, LookupError) as e:
            raise ActionError(str(e)) from None


def set_account_type(paths: DataPaths, account_key: str, account_type: str) -> None:
    if account_type not in ACCOUNT_TYPES:
        raise ActionError(f"The account type must be one of: {', '.join(ACCOUNT_TYPES)}.")
    with _repo(paths) as repo:
        try:
            _accounts(repo, paths).set_type(account_key, account_type)
        except LookupError as e:
            raise ActionError(str(e)) from None


def name_waiting_file(paths: DataPaths, file_hash: str, name: str) -> None:
    """Give the account of a file with no account number its name. The next sync imports it."""
    name = " ".join(name.split())
    if not name:
        raise ActionError("Enter a name for the account.")
    with _repo(paths) as repo:
        repo.set_file_account_name(file_hash, name)


# --- review items --------------------------------------------------------------------------
def confirm_held(paths: DataPaths, snapshot_id: int) -> None:
    with _repo(paths) as repo:
        try:
            snapshots.confirm_held(repo, snapshot_id)
        except LookupError:
            raise ActionError("That statement is no longer held.") from None


def discard_held(paths: DataPaths, snapshot_id: int) -> None:
    with _repo(paths) as repo:
        try:
            snapshots.reject_held(repo, snapshot_id)
        except LookupError:
            raise ActionError("That statement is no longer held.") from None


def dismiss_item(paths: DataPaths, item_id: int) -> None:
    with _repo(paths) as repo:
        if not repo.set_review_status(item_id, "dismissed"):
            raise ActionError("That item no longer exists.")
