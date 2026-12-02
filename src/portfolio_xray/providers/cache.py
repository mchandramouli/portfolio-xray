"""A caching wrapper over any SecurityDataProvider, backed by `securities` and `fund_profiles`.

* A hit never calls the provider.
* A miss ("the provider does not know this ticker") is cached too.
* A transient `ProviderError` is not cached: the next run retries.
* Entries older than `lookup_max_age_days` (90 by default) are asked for again. If that fails
  for any reason the stored row is used and left unstamped, so the next run asks again.
"""

from __future__ import annotations

import json

from ..db.repo import Repo
from ..freshness import Freshness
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
        max_age_days: int | None = None,
        provider_name: str = "yfinance",
        freshness: Freshness | None = None,
    ):
        self.inner, self.repo, self.aliases = inner, repo, aliases
        self.freshness = freshness or Freshness(max_age_days or 90)
        self.max_age = self.freshness.max_age
        self.provider_name = provider_name
        self.errors: list[str] = []
        self._failed: set[str] = set()  # tickers whose lookup failed this run: not asked twice
        self.activity = None  # callable(text), set by sync

    def _fresh(self, fetched_at: str | None) -> bool:
        if not fetched_at:
            return False
        return self.freshness.is_fresh(fetched_at)

    HOST = "yahoo finance"

    def failed_lookup(self, ticker: str) -> bool:
        """True when asking the data provider about `ticker` failed during this run."""
        return ticker in self._failed

    def retry(self, ticker: str) -> None:
        """Allow one more ask for a ticker that failed earlier in this run (the refresh step at
        the end of a run does this once for each missing lookup)."""
        self._failed.discard(ticker)

    def new_run(self) -> None:
        """Forget this run's failures (a save from the page starts with a clean slate)."""
        self._failed.clear()
        self.errors.clear()
        self.freshness.reset()

    def _stored_or_none(self, row, what: str, exc: BaseException | None, kind: str = "stock"):
        """A refresh did not happen. The stored row, if it has a fetch date, is used and the
        failure is counted; the row is not stamped, so the next run asks again. With nothing
        stored the lookup is counted as missing, and is asked for again next run."""
        stored = row is not None and bool(row["fetched_at"])
        self.freshness.failure(self.HOST, what, exc, stored=stored, kind=kind)
        if stored:
            self.freshness.used_stored(row["fetched_at"])

    # --- securities -------------------------------------------------------------------
    def security(self, ticker: str) -> SecurityInfo | None:
        sid = ticker_security_id(ticker, self.aliases)
        if sid is None:
            return None
        row = self.repo.get_security(sid)
        if row and self._fresh(row["fetched_at"]):
            return None if row["security_type"] == UNKNOWN else _security_from_row(row)
        if self.freshness.host_down(self.HOST) or ticker in self._failed:  # not asked again
            self._stored_or_none(row, ticker, None)
            usable = row is not None and row["security_type"] not in (UNKNOWN, None)
            return _security_from_row(row) if usable and row["fetched_at"] else None
        if self.activity:
            self.activity(f"Looking up ticker {ticker}...")
        try:
            info = self.inner.security(ticker)
        except Exception as e:  # any reason: use what is stored; try again next run
            if isinstance(e, ProviderError):
                self.errors.append(str(e))
            self._failed.add(ticker)
            self._stored_or_none(row, ticker, e)
            return _security_from_row(row) if row and row["security_type"] != UNKNOWN else None
        self.freshness.success(self.HOST, ticker)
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
        # What is stored for this ticker: its fund profile, or else the stock row that says it is
        # not a fund (stale, so asked again). Either one means a failure is a failed refresh.
        basis, kind = (row, "profile") if row is not None else (known, "stock")
        if self.freshness.host_down(self.HOST) or ticker in self._failed:  # not asked again
            self._stored_or_none(basis, ticker, None, kind)
            return _fund_from_row(row) if row is not None else None
        if self.activity:
            self.activity(f"Looking up ticker {ticker}...")  # most tickers are stocks
        try:
            info = self.inner.fund(ticker)
        except Exception as e:  # any reason: use what is stored; try again next run
            if isinstance(e, ProviderError):
                self.errors.append(str(e))
            self._failed.add(ticker)
            self._stored_or_none(basis, ticker, e, kind)
            return _fund_from_row(row) if row else None
        self.freshness.success(self.HOST, ticker)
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
