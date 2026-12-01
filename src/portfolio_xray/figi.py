"""OpenFIGI: equity rows only, CUSIP then ISIN, US listing preferred, share-class FIGI as the ID.

- Debt rows are never looked up (design: bonds are grouped, not resolved one by one).
- 10 identifiers per request. The rate limit lives in `http.py`.
- No `exchCode` filter on the first pass: it only costs a retry for non-US-domiciled names.
- A listing with `exchCode` US is preferred. With none, the security keeps its share-class FIGI
  and has no ticker.
- Misses are stored (`identifier_map.security_id` NULL) so they are not asked again.
- Requests carry only identifiers. The SEC contact never reaches this host (`http.py`).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .db.repo import Repo
from .http import HttpClient
from .providers.symbols import normalize_symbol

MAPPING_URL = "https://api.openfigi.com/v3/mapping"
BATCH = 10  # jobs per request without a key
BATCH_WITH_KEY = 100  # with a key
# Limits per https://www.openfigi.com/api/documentation (checked 2026-11-30): without a key 25
# requests a minute and 10 jobs a request; with a key 250 requests a minute and 100 jobs. The
# request rate is enforced per host in `http.py`.
EQUITY_CATEGORIES = {"EC", "EP"}  # N-PORT: common and preferred equity
CUSIP_RE = re.compile(r"^[0-9A-Z]{8}[0-9]$")
ISIN_RE = re.compile(r"^[A-Z]{2}[0-9A-Z]{9}[0-9]$")
Progress = Callable[[int, int], None]


class FigiError(RuntimeError):
    pass


def pick_listing(data: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Equity listings first, then the US one. None when there is nothing usable."""
    if not data:
        return None
    equity = [x for x in data if x.get("marketSector") == "Equity"] or data
    us = [x for x in equity if x.get("exchCode") == "US"]
    return (us or equity)[0]


def security_id_of(listing: Mapping[str, Any]) -> str | None:
    return listing.get("shareClassFIGI") or listing.get("compositeFIGI") or listing.get("figi")


def is_equity(row: Mapping[str, Any]) -> bool:
    return (row.get("asset_category") or "") in EQUITY_CATEGORIES


class FigiResolver:
    def __init__(
        self,
        repo: Repo,
        http: HttpClient,
        *,
        sleep: Callable[[float], None] = time.sleep,
        retries: int = 5,
        retry_wait: float = 30.0,
    ):
        self.repo, self.http = repo, http
        self._sleep, self._retries, self._retry_wait = sleep, retries, retry_wait
        self.activity = None  # callable(text), set by sync

    @property
    def batch_size(self) -> int:
        return BATCH_WITH_KEY if getattr(self.http, "has_figi_key", False) else BATCH

    # --- network ----------------------------------------------------------------------
    def _post(self, jobs: list[dict[str, str]]) -> list[dict[str, Any]]:
        for attempt in range(self._retries):
            r = self.http.post_json(MAPPING_URL, jobs)
            if r.status == 429:
                self._sleep(self._retry_wait * (attempt + 1))
                continue
            if not r.ok:
                raise FigiError(f"OpenFIGI: HTTP {r.status}")
            out = r.json()
            if not isinstance(out, list) or len(out) != len(jobs):
                raise FigiError("OpenFIGI: answer does not match the request")
            return out
        raise FigiError("OpenFIGI: rate limited, giving up")

    def _lookup(
        self,
        id_type: str,
        wire_type: str,
        values: list[str],
        progress: Progress | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str | None]:
        """security_id (or None) for each value, asking the network only for unknown ones."""
        known = self.repo.get_identifiers(id_type, values)
        todo = [v for v in dict.fromkeys(values) if v not in known]
        size = self.batch_size
        if todo and self.activity:
            self.activity(f"Looking up {len(todo):,} {id_type} identifiers with OpenFIGI...")
        for i in range(0, len(todo), size):
            batch = todo[i : i + size]
            answers = self._post(
                [{"idType": wire_type, "idValue": v, **(extra or {})} for v in batch]
            )
            for v, ans in zip(batch, answers, strict=True):
                sid = None
                listing = pick_listing(ans.get("data") or []) if isinstance(ans, dict) else None
                if listing is not None:
                    sid = security_id_of(listing)
                    if sid:
                        self._store_security(sid, listing, id_type, v)
                self.repo.put_identifier(id_type, v, sid)
                known[v] = sid
            self.repo.commit()
            if progress:
                progress(min(i + size, len(todo)), len(todo))
        return known

    def _store_security(self, sid: str, listing: Mapping[str, Any], id_type: str, value: str):
        us = listing.get("exchCode") == "US"
        sector = listing.get("marketSector")
        self.repo.upsert_security_identity(
            sid,
            figi=listing.get("shareClassFIGI") or listing.get("figi"),
            ticker=normalize_symbol(listing.get("ticker")) if us else None,
            cusip=value if id_type == "CUSIP" else None,
            isin=value if id_type == "ISIN" else None,
            name=listing.get("name"),
            # equities keep OpenFIGI's security type; anything else keeps the market sector
            # (Govt, Corp, Muni, Mtge), which is what bond classification needs
            security_type=listing.get("securityType") if sector == "Equity" else sector,
        )

    # --- public -----------------------------------------------------------------------
    def resolve_rows(
        self, rows: Iterable[Mapping[str, Any]], progress: Progress | None = None
    ) -> dict[int, str | None]:
        """line_no -> security_id for equity rows. Others are absent from the result.

        CUSIP first. A row whose CUSIP is missing or not found goes on to its ISIN.
        """
        eq = [r for r in rows if is_equity(r)]
        cusips = [r["cusip"] for r in eq if r.get("cusip") and CUSIP_RE.match(r["cusip"])]
        by_cusip = self._lookup("CUSIP", "ID_CUSIP", cusips, progress) if cusips else {}
        out: dict[int, str | None] = {}
        need_isin: list[Mapping[str, Any]] = []
        for r in eq:
            sid = by_cusip.get(r.get("cusip") or "")
            if sid:
                out[r["line_no"]] = sid
            else:
                need_isin.append(r)
        isins = [r["isin"] for r in need_isin if r.get("isin") and ISIN_RE.match(r["isin"])]
        by_isin = self._lookup("ISIN", "ID_ISIN", isins, progress) if isins else {}
        for r in need_isin:
            out[r["line_no"]] = by_isin.get(r.get("isin") or "")
        return out

    def resolve_filing(
        self, filing_id: int, progress: Progress | None = None
    ) -> dict[int, str | None]:
        """Resolve a stored filing's equity rows and write `fund_holdings.security_id`."""
        rows = [dict(r) for r in self.repo.holdings_of(filing_id)]
        found = self.resolve_rows(rows, progress)
        self.repo.set_holding_securities(filing_id, {k: v for k, v in found.items() if v})
        self.repo.commit()
        return found

    # --- other identifier kinds ---------------------------------------------------------
    def resolve_tickers(
        self, tickers: Iterable[str], progress: Progress | None = None
    ) -> dict[str, str | None]:
        """Share-class FIGI for US-listed tickers (directly held stocks). Yahoo's `BRK-B` is
        sent as `BRK/B`. Only tickers go over the wire."""
        wire = {t: t.replace("-", "/") for t in dict.fromkeys(tickers) if t}
        got = self._lookup(
            "TICKER", "TICKER", list(wire.values()), progress,
            extra={"exchCode": "US", "marketSecDes": "Equity"},
        )  # fmt: skip
        return {t: got.get(w) for t, w in wire.items()}

    def resolve_cusips(
        self, cusips: Iterable[str], progress: Progress | None = None
    ) -> dict[str, str | None]:
        """Any CUSIP (bonds included), asked once and cached, misses too."""
        vals = [c for c in dict.fromkeys(cusips) if c and CUSIP_RE.match(c)]
        return self._lookup("CUSIP", "ID_CUSIP", vals, progress) if vals else {}

    def bond_info(self, cusip: str | None) -> tuple[str | None, str | None] | None:
        """(market sector, name) of an identified CUSIP, or None when it is unknown."""
        if not cusip:
            return None
        sid = self.resolve_cusips([cusip]).get(cusip)
        row = self.repo.get_security(sid) if sid else None
        return (row["security_type"], row["name"]) if row else None
