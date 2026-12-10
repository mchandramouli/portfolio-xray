"""A caching wrapper over any SecurityDataProvider, backed by `securities` and `fund_profiles`.

* A hit never calls the provider.
* A miss ("the provider does not know this ticker") is cached too.
* A transient `ProviderError` is not cached: the next run retries.
* Entries older than `max_age_days` (monthly, per the design) are fetched again.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from ..db.repo import Repo
from ..models import FundInfo, SecurityInfo
from .base import ProviderError, SecurityDataProvider  # noqa: F401
from .symbols import ticker_security_id

UNKNOWN = "UNKNOWN"
FUND_TYPES = {"ETF", "MUTUALFUND", "MONEYMARKET", "INDEX"}  # quote types that mean a fund


class CachedProvider:
    def __init__(
        self,
        inner: SecurityDataProvider,
        repo: Repo,
        aliases: dict[str, str] | None = None,
        max_age_days: int = 30,
        provider_name: str = "yfinance",
    ):
        self.inner, self.repo, self.aliases = inner, repo, aliases
        self.max_age = timedelta(days=max_age_days)
        self.provider_name = provider_name
        self.errors: list[str] = []
        self.activity = None  # callable(text), set by sync

    def _fresh(self, fetched_at: str | None) -> bool:
        if not fetched_at:
            return False
        return datetime.now(UTC) - datetime.fromisoformat(fetched_at) < self.max_age

    # --- securities -------------------------------------------------------------------
    def security(self, ticker: str) -> SecurityInfo | None:
        sid = ticker_security_id(ticker, self.aliases)
        if sid is None:
            return None
        row = self.repo.get_security(sid)
        if row and self._fresh(row["fetched_at"]):
            return None if row["security_type"] == UNKNOWN else _security_from_row(row)
        if self.activity:
            self.activity(f"Looking up ticker {ticker}...")
        try:
            info = self.inner.security(ticker)
        except ProviderError as e:
            self.errors.append(str(e))
            return _security_from_row(row) if row and row["security_type"] != UNKNOWN else None
        if info is None:
            self.repo.put_security(
                sid, ticker=sid.removeprefix("TICKER:"), security_type=UNKNOWN,
                provider=self.provider_name,
            )  # fmt: skip
            return None
        self.repo.put_security(
            sid, ticker=info.ticker, name=info.name, security_type=info.security_type or "OTHER",
            country=info.country, sector=info.sector, market_cap=info.market_cap,
            provider=self.provider_name,
        )  # fmt: skip
        return info

    # --- funds ------------------------------------------------------------------------
    def fund(self, ticker: str) -> FundInfo | None:
        sid = ticker_security_id(ticker, self.aliases)
        if sid is None:
            return None
        key = sid.removeprefix("TICKER:")
        row = self.repo.get_fund_profile(key)
        if row and self._fresh(row["fetched_at"]):
            return _fund_from_row(row)
        known = self.repo.get_security(sid)
        if (
            row is None
            and known
            and self._fresh(known["fetched_at"])
            and known["security_type"] not in FUND_TYPES
        ):
            return None  # already looked up, and it is a stock (or unknown), not a fund
        if self.activity:
            self.activity(f"Looking up ticker {ticker}...")  # most tickers are stocks
        try:
            info = self.inner.fund(ticker)
        except ProviderError as e:
            self.errors.append(str(e))
            return _fund_from_row(row) if row else None
        if info is None:
            return None  # not a fund, or unknown; the securities row records which
        if self.activity:
            self.activity(f"Looking up fund {ticker}...")  # now known to be one
        self.repo.put_fund_profile(
            key, info.name, info.category,
            json.dumps(info.asset_classes), json.dumps(info.sector_weightings),
            json.dumps(list(info.top_holdings)),
        )  # fmt: skip
        return info


def _security_from_row(row) -> SecurityInfo:
    return SecurityInfo(
        ticker=row["ticker"], name=row["name"], security_type=row["security_type"],
        sector=row["sector"], country=row["country"], market_cap=row["market_cap"],
    )  # fmt: skip


def _fund_from_row(row) -> FundInfo:
    return FundInfo(
        ticker=row["fund_ticker"],
        name=row["name"],
        category=row["category"],
        asset_classes=json.loads(row["asset_classes"] or "{}"),
        sector_weightings=json.loads(row["sector_weightings"] or "{}"),
        top_holdings=tuple(tuple(x) for x in json.loads(row["top_holdings"] or "[]")),
    )
