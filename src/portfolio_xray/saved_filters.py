"""Named filters for the Portfolio view, kept in `filters.yaml` in the data folder's config.

Each filter is a name and the accounts (by account key), account types and institutions that
were chosen. Nothing else is stored: no label, no account number, no amount, no contact. The
file is rewritten whole, atomically, like the overrides file. A purge does not touch it.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

from .accounts import ACCOUNT_TYPES, UNKNOWN_TYPE

HEADER = "# Rewritten by the Portfolio filter modal: comments are not kept.\n"
KEY = re.compile(r"[0-9a-f]{32}")  # an account key is a salted hash, never a label or a number
INSTITUTION = re.compile(r"[a-z0-9_ -]{1,40}")
MAX_NAME = 60
MAX_ITEMS = 200


class FilterError(ValueError):
    """The filter or the file is not usable; the message is a sentence fit to show."""


def clean_name(name: object) -> str:
    text = name.strip() if isinstance(name, str) else ""
    if not text or len(text) > MAX_NAME:
        raise FilterError(f"A filter name is 1 to {MAX_NAME} characters.")
    if "/" in text or any(ord(c) < 32 for c in text):
        raise FilterError("A filter name cannot hold a slash or a control character.")
    return text


def _list(raw: object, what: str, ok) -> list[str]:
    if raw is None:
        return []
    if (
        not isinstance(raw, list)
        or len(raw) > MAX_ITEMS
        or not all(isinstance(x, str) for x in raw)
    ):
        raise FilterError(f"The {what} must be a list of text values.")
    out = list(dict.fromkeys(x.strip() for x in raw))  # no repeats, order kept
    if not all(ok(x) for x in out):
        raise FilterError(f"One of the {what} is not valid.")
    return out


def clean_filter(name: object, accounts=None, account_types=None, institutions=None) -> dict:
    """The stored form of a filter. Refuses anything that is not an account key, a known
    account type or a plain institution id, so no label or number can reach the file."""
    return {
        "name": clean_name(name),
        "accounts": _list(accounts, "accounts", lambda x: bool(KEY.fullmatch(x))),
        "account_types": _list(
            account_types, "account types", lambda x: x in (*ACCOUNT_TYPES, UNKNOWN_TYPE)
        ),
        "institutions": _list(
            institutions, "institutions", lambda x: bool(INSTITUTION.fullmatch(x))
        ),
    }


def load(path: Path) -> list[dict]:
    """The saved filters in file order. An absent file has none; a file that cannot be read
    back raises FilterError."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError:
        raise FilterError("The saved filters file could not be read.") from None
    listed = data.get("filters") if isinstance(data, dict) else None
    if listed is None:
        return []
    if not isinstance(listed, list) or not all(isinstance(x, dict) for x in listed):
        raise FilterError("The saved filters file could not be read.")
    return [
        clean_filter(
            x.get("name"), x.get("accounts"), x.get("account_types"), x.get("institutions")
        )
        for x in listed
    ]


def _write(path: Path, filters: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(HEADER + yaml.safe_dump({"filters": filters}, sort_keys=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(path: Path, flt: dict) -> None:
    """Add the filter, or replace the one with the same name (in its place in the file)."""
    current = load(path)
    for i, x in enumerate(current):
        if x["name"] == flt["name"]:
            current[i] = flt
            break
    else:
        current.append(flt)
    _write(Path(path), current)


def delete(path: Path, name: str) -> bool:
    """Remove the filter with this name; False, and nothing written, when there is none."""
    current = load(path)
    kept = [x for x in current if x["name"] != name]
    if len(kept) == len(current):
        return False
    _write(Path(path), kept)
    return True


def selection(flt: dict, options: list[dict]) -> dict:
    """What a saved filter selects now, from the engine's own list of open accounts (`options`:
    `account_key`, `account_type`, `institution`): its accounts that are still open, its account
    types and institutions that an open account still has. The one rule, used by every route."""
    keys = {o["account_key"] for o in options}
    types = {o["account_type"] for o in options}
    insts = {o["institution"] for o in options}
    return {
        "accounts": [a for a in flt["accounts"] if a in keys],
        "account_types": [t for t in flt["account_types"] if t in types],
        "institutions": [i for i in flt["institutions"] if i in insts],
    }


def is_live(flt: dict, options: list[dict]) -> bool:
    """A filter is live when every box in which it names something still has a value left, and
    it names something. One that is not would select all accounts if its emptied lists were
    passed on, so it is never used."""
    now = selection(flt, options)
    named = [k for k in now if flt[k]]
    return bool(named) and all(now[k] for k in named)


def prune(path: Path, options: list[dict]) -> int:
    """Delete from the file every filter that is not live; the number deleted. The file is not
    touched when none is."""
    path = Path(path)
    current = load(path)
    kept = [x for x in current if is_live(x, options)]
    if len(kept) == len(current):
        return 0
    _write(path, kept)
    return len(current) - len(kept)
