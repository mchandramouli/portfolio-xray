"""What the web app may change, by calling the engine's API.

Until 3.20 rewrites the page, its views still call these functions with a `paths` argument.
They no longer open a database: each one is a request to the engine, the one process that owns
it. Errors are the engine's plain sentences.
"""

from __future__ import annotations

from .engine.client import EngineClient, EngineError, EngineUnreachable
from .paths import DataPaths


class ActionError(ValueError):
    """A refusal with a message fit to show the user."""


def _post(path: str, body: dict | None = None):
    try:
        return EngineClient().post(path, body)
    except EngineError as e:
        raise ActionError(str(e)) from None
    except EngineUnreachable:
        raise ActionError("The engine is not answering. Try again in a moment.") from None


def save_sec_contact(paths: DataPaths, contact: str) -> None:
    _post("/settings/contact", {"contact": contact})


def save_openfigi_key(paths: DataPaths, key: str) -> str:
    return _post("/settings/openfigi-key", {"key": key})["stored_in"]


def clear_openfigi_key(paths: DataPaths) -> None:
    try:
        EngineClient().request("DELETE", "/settings/openfigi-key")
    except EngineError as e:
        raise ActionError(str(e)) from None
    except EngineUnreachable:
        raise ActionError("The engine is not answering. Try again in a moment.") from None


def name_account(paths: DataPaths, account_key: str, name: str) -> None:
    _post(f"/accounts/{account_key}/name", {"name": name})


def set_account_type(paths: DataPaths, account_key: str, account_type: str) -> None:
    _post(f"/accounts/{account_key}/type", {"account_type": account_type})


def name_waiting_file(paths: DataPaths, file_hash: str, name: str) -> None:
    _post(f"/files/{file_hash}/name", {"name": name})


def confirm_held(paths: DataPaths, snapshot_id: int) -> None:
    _post(f"/snapshots/{snapshot_id}/confirm")


def discard_held(paths: DataPaths, snapshot_id: int) -> None:
    _post(f"/snapshots/{snapshot_id}/discard")


def dismiss_item(paths: DataPaths, item_id: int) -> None:
    _post(f"/review/items/{item_id}/dismiss")
