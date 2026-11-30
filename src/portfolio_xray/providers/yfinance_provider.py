"""yfinance as the first SecurityDataProvider.

The network call is one injectable function (`fetch_raw`), so tests run on recorded responses.
Only tickers are sent. Sequential: about 0.34 s per ticker, no throttling seen in the spike.

Raw record (what fixtures store):
  {"info": {"quoteType", "longName", "sector", "country", "marketCap", "category"},
   "fund": {"overview_category", "asset_classes", "sector_weightings", "top_holdings"} | null}
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ..models import FundInfo, SecurityInfo
from .base import ProviderError
from .symbols import normalize_symbol

FUND_TYPES = {"ETF", "MUTUALFUND"}
RawFetcher = Callable[[str], "dict[str, Any] | None"]


def fetch_raw_yfinance(ticker: str) -> dict[str, Any] | None:  # pragma: no cover - live network
    """None when Yahoo does not know the ticker; ProviderError on a transient failure."""
    import yfinance as yf

    try:
        tk = yf.Ticker(ticker)
        info = tk.info or {}
    except Exception as e:
        raise ProviderError(f"{ticker}: {type(e).__name__}") from e
    if not info or not info.get("quoteType"):
        return None
    keep = ("quoteType", "longName", "shortName", "sector", "country", "marketCap", "category")
    rec: dict[str, Any] = {"info": {k: info.get(k) for k in keep}, "fund": None}
    if info.get("quoteType") in FUND_TYPES:
        fund: dict[str, Any] = {}
        try:
            fd = tk.funds_data
        except Exception as e:
            raise ProviderError(f"{ticker}: funds_data {type(e).__name__}") from e
        for name in ("asset_classes", "sector_weightings"):
            try:
                fund[name] = getattr(fd, name) or {}
            except Exception:
                fund[name] = {}
        try:
            th = fd.top_holdings
            fund["top_holdings"] = (
                {sym: float(row["Holding Percent"]) for sym, row in th.iterrows()}
                if th is not None and len(th)
                else {}
            )
        except Exception:
            fund["top_holdings"] = {}
        try:
            fund["overview_category"] = (fd.fund_overview or {}).get("categoryName")
        except Exception:
            fund["overview_category"] = None
        rec["fund"] = fund
    return rec


def _category(rec: Mapping[str, Any]) -> str | None:
    """Fund overview category first, then the info category. Either may be missing."""
    fund = rec.get("fund") or {}
    for c in (fund.get("overview_category"), (rec.get("info") or {}).get("category")):
        if isinstance(c, str) and c.strip():
            return c.strip()
    return None


def security_from_raw(ticker: str, rec: Mapping[str, Any]) -> SecurityInfo:
    i = rec.get("info") or {}
    cap = i.get("marketCap")
    return SecurityInfo(
        ticker=ticker,
        name=i.get("longName") or i.get("shortName"),
        security_type=i.get("quoteType"),
        sector=i.get("sector") or None,
        country=i.get("country") or None,
        market_cap=int(cap) if isinstance(cap, int | float) and cap > 0 else None,
    )


def fund_from_raw(ticker: str, rec: Mapping[str, Any]) -> FundInfo | None:
    fund = rec.get("fund")
    if fund is None:
        return None
    i = rec.get("info") or {}
    return FundInfo(
        ticker=ticker,
        name=i.get("longName") or i.get("shortName"),
        category=_category(rec),
        asset_classes={k: float(v) for k, v in (fund.get("asset_classes") or {}).items() if v},
        sector_weightings={
            k: float(v) for k, v in (fund.get("sector_weightings") or {}).items() if v
        },
        top_holdings=tuple((k, float(v)) for k, v in (fund.get("top_holdings") or {}).items()),
    )


class YFinanceProvider:
    """Looks tickers up through `fetch_raw` and remembers each answer for this run."""

    name = "yfinance"

    def __init__(
        self, fetch_raw: RawFetcher | None = None, aliases: Mapping[str, str] | None = None
    ):
        self._fetch = fetch_raw or fetch_raw_yfinance
        self._aliases = aliases
        self._memo: dict[str, dict[str, Any] | None] = {}
        self.calls = 0

    def _raw(self, symbol: str) -> tuple[str | None, dict[str, Any] | None]:
        t = normalize_symbol(symbol, self._aliases)
        if t is None:
            return None, None
        if t not in self._memo:
            self.calls += 1
            self._memo[t] = self._fetch(t)
        return t, self._memo[t]

    def security(self, ticker: str) -> SecurityInfo | None:
        t, rec = self._raw(ticker)
        return security_from_raw(t, rec) if rec else None

    def fund(self, ticker: str) -> FundInfo | None:
        t, rec = self._raw(ticker)
        return fund_from_raw(t, rec) if rec else None
