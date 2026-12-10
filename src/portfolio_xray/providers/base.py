from __future__ import annotations

from typing import Protocol

from ..models import FundInfo, SecurityInfo


class SecurityDataProvider(Protocol):
    def security(self, ticker: str) -> SecurityInfo | None: ...
    def fund(self, ticker: str) -> FundInfo | None: ...


class ProviderError(Exception):
    """A transient failure (network, throttling). Never cached, so the next run retries."""
