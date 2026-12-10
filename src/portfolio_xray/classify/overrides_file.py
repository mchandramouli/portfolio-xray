"""Write one entry into overrides.yaml: atomic, other entries kept.

Saving rewrites the file, so YAML comments are not kept. The first line says so.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import yaml

from ..config import (
    ConfigError,
    Override,
    _load_yaml,
    load_overrides,
    parse_override,
    parse_overrides,
)

HEADER = "# Rewritten by the Classify screen and `portfolio classify set`: comments are not kept.\n"


def entry_dict(
    key: str,
    value: str,
    *,
    proxy: str | None = None,
    rows: list[dict[str, Any]] | None = None,
    status: str = "confirmed",
) -> dict[str, Any]:
    """An overrides.yaml entry. Empty row fields are left out."""
    entry: dict[str, Any] = {"match": {key: value.strip()}}
    if proxy:
        entry["proxy"] = proxy.strip().upper()
    if rows:
        entry["rows"] = [
            {k: v for k, v in r.items() if v not in (None, "", "Unknown")} for r in rows
        ]
    entry["status"] = status
    return entry


def _same_match(a: Override, b: Override) -> bool:
    return (a.key, a.value) == (b.key, b.value)


def _write(path: Path, data: dict[str, Any]) -> None:
    """Atomic: a temporary file in the same folder, fsynced, then renamed over the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_entry(path: Path, entry: dict[str, Any]) -> Override:
    """Insert or replace the entry with the same match. Raises ConfigError, writing nothing,
    when the entry or the existing file is invalid."""
    path = Path(path)
    new = parse_override(entry, "entry")
    data = _load_yaml(path if path.exists() else None)
    parse_overrides(data)  # refuse to rewrite a file we could not read back
    kept = [
        raw
        for i, raw in enumerate(data.get("overrides") or [])
        if not _same_match(parse_override(raw, f"overrides[{i}]"), new)
    ]
    data = {**data, "overrides": [*kept, entry]}
    parse_overrides(data)
    _write(path, data)
    return new


def remove_entry(path: Path, key: str, value: str) -> bool:
    """Take the entry that matches `key` = `value` out of the file; every other entry and the
    aliases stay. False (and nothing written) when there is no such entry. The match is the
    same one a save uses: the value is trimmed and read in upper case."""
    path = Path(path)
    if not path.exists():
        return False
    target = parse_override({"match": {key: value}, "proxy": "X"}, "entry")
    data = _load_yaml(path)
    parse_overrides(data)
    listed = data.get("overrides") or []
    kept = [
        raw
        for i, raw in enumerate(listed)
        if not _same_match(parse_override(raw, f"overrides[{i}]"), target)
    ]
    if len(kept) == len(listed):
        return False
    _write(path, {**data, "overrides": kept})
    return True


def saved_entries(path: Path) -> list[Override]:
    """The entries of the file, in file order (an absent file has none)."""
    return list(load_overrides(path if Path(path).exists() else None).items)


__all__ = ["ConfigError", "entry_dict", "remove_entry", "save_entry", "saved_entries"]
