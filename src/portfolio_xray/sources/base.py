"""The source protocol. A source turns one input (file, MCP call, API) into statements."""

from __future__ import annotations

from typing import Literal, Protocol

from ..models import Statement


class HoldingsSource(Protocol):
    id: str
    kind: Literal["file", "mcp", "api"]

    def fetch(self) -> list[Statement]: ...
