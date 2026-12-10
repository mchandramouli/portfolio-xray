"""Plugin registry and format auto-detection."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path

_REGISTRY: dict[str, type] = {}
ENTRY_POINT_GROUP = "portfolio_xray.sources"


class AmbiguousFormat(Exception):
    pass


def register_source(source_id: str):
    def deco(cls):
        if source_id in _REGISTRY and _REGISTRY[source_id] is not cls:
            raise ValueError(f"source id {source_id!r} already registered")
        cls.id = source_id
        _REGISTRY[source_id] = cls
        return cls

    return deco


def load_entry_points() -> None:
    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        ep.load()


def all_sources() -> dict[str, type]:
    return dict(_REGISTRY)


def get_source(source_id: str) -> type:
    try:
        return _REGISTRY[source_id]
    except KeyError:
        raise KeyError(f"no source {source_id!r}; known: {sorted(_REGISTRY)}") from None


def detect_all(path: Path) -> list[type]:
    return [c for c in _REGISTRY.values() if c.detect(Path(path))]


def detect(path: Path) -> type | None:
    """The plugin for this file, or None. Highest `priority` wins; a tie is an error."""
    found = detect_all(path)
    if not found:
        return None
    top = max(c.priority for c in found)
    best = [c for c in found if c.priority == top]
    if len(best) > 1:
        raise AmbiguousFormat(f"{Path(path).name} matches {sorted(c.id for c in best)}")
    return best[0]
