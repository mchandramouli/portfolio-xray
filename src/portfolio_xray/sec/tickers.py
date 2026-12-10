"""Fund ticker -> CIK, series ID and class ID, from SEC `company_tickers_mf.json`.

The file covers ETFs and mutual funds. One CIK holds many series (VOO, VTI and VB share one),
so everything downstream keys on the series ID. A ticker that is not in the file (grantor
trusts such as IAU, unit trusts such as SPY) returns None. The map is cached in `funds` and
refreshed when older than `max_age_days`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from ..db.repo import Repo
from ..freshness import FetchError, Freshness
from ..http import HttpClient
from ..providers.symbols import normalize_symbol

TICKERS_URL = "https://www.sec.gov/files/company_tickers_mf.json"


@dataclass(frozen=True)
class FundSeries:
    ticker: str
    cik: str
    series_id: str
    class_id: str


class TickerMap:
    def __init__(
        self, repo: Repo, http: HttpClient, max_age_days: int | None = None,
        freshness: Freshness | None = None,
    ):  # fmt: skip
        self.freshness = freshness or Freshness(max_age_days or 90)
        self.repo, self.http, self.max_age = repo, http, self.freshness.max_age
        self._checked = False

    def new_run(self) -> None:
        self._checked = False  # the fund list is asked for again, once, in the next run

    def _stale(self) -> bool:
        ts = self.repo.funds_fetched_at()
        if ts is None:
            return True
        return datetime.now(UTC) - datetime.fromisoformat(ts) > self.max_age

    def load(self, force: bool = False) -> int:
        """Fetch and cache the map when it is missing or stale. Returns rows loaded (0 = cached)."""
        if not force and not self._stale():
            return 0
        r = self.http.get(TICKERS_URL)
        if not r.ok:
            raise FetchError(f"SEC ticker file: HTTP {r.status}", r.status)
        d = r.json()
        idx = {f: i for i, f in enumerate(d["fields"])}
        rows = [
            (
                str(x[idx["symbol"]]).upper(),
                str(x[idx["cik"]]).zfill(10),
                x[idx["seriesId"]],
                x[idx["classId"]],
            )
            for x in d["data"]
            if x[idx["symbol"]]
        ]
        self.repo.replace_funds(rows)
        return len(rows)

    def lookup(
        self, ticker: str | None, aliases: dict[str, str] | None = None
    ) -> FundSeries | None:
        t = normalize_symbol(ticker, aliases) if ticker else None
        if not t:
            return None
        if not self._checked:
            self._checked = True  # once per run, whatever happens
            try:
                self.load()
                self.freshness.success("sec.gov", "fund list")
            except Exception as e:  # any reason: the stored list is used; nothing stored: no match
                stored = self.repo.funds_fetched_at()
                self.freshness.failure(
                    "sec.gov", "fund list", e, stored=stored is not None, kind="list"
                )
                self.freshness.used_stored(stored)
        row = self.repo.get_fund(t.upper())
        if row is None:
            return None
        return FundSeries(row["fund_ticker"], row["cik"], row["series_id"], row["class_id"])

    def series_of(self, tickers: list[str]) -> dict[str, FundSeries | None]:
        return {t: self.lookup(t) for t in tickers}
