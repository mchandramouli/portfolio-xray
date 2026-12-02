"""Find a fund's N-PORT-P filing, parse it, and store each period.

Finding: SEC's per-series feed (`browse-edgar` with the series ID in `CIK`) lists one series'
NPORT-P filings, newest first. Proved in task 2.1; no scan of the CIK's filings is needed.

Buckets (design "Normalizing fund weights"):
- `lending_collateral`: a row that is securities-lending collateral. Excluded, weight NULL.
- `other`: a derivative element, or a payoff profile that is not Long. Netted per fund.
- `included`: everything else.
Weight = value / (included + other). Weights sum to exactly 1.0 over included and other rows.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from ..db.repo import Repo
from ..freshness import FetchError, Freshness
from ..http import HttpClient

NS = {"n": "http://www.sec.gov/edgar/nport"}
FEED_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/primary_doc.xml"
FLAG_OTHER_SHARE = 0.10


class FilingNotFound(LookupError):
    pass


@dataclass
class ParsedFiling:
    series_id: str
    period_date: str
    holdings: list[dict]
    other_weight: float  # net weight of the "other" rows; signed
    net_assets_cents: int | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def other_flagged(self) -> bool:
        return abs(self.other_weight) > FLAG_OTHER_SHARE


def to_cents(text: str | None) -> int:
    d = Decimal((text or "0").strip() or "0")
    return int((d * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _t(e: ET.Element, path: str) -> str:
    return (e.findtext(path, namespaces=NS) or "").strip()


def _clean(v: str) -> str | None:
    return None if v in ("", "N/A") else v


def parse_nport(xml: bytes) -> ParsedFiling:
    root = ET.fromstring(xml)
    gen = root.find(".//n:genInfo", NS)
    if gen is None:
        raise ValueError("not an N-PORT filing: no genInfo")
    series_id = _t(gen, "n:seriesId")
    period = _t(gen, "n:repPdDate")
    if not series_id or not period:
        raise ValueError("N-PORT filing without series ID or period")
    date.fromisoformat(period)
    net = _t(root, ".//n:fundInfo/n:netAssets")

    rows: list[dict] = []
    for i, e in enumerate(root.findall(".//n:invstOrSecs/n:invstOrSec", NS), start=1):
        isin_el = e.find("n:identifiers/n:isin", NS)
        cond = e.find("n:issuerConditional", NS)
        sl = e.find("n:securityLending", NS)
        collateral = sl is not None and (
            _t(sl, "n:isCashCollateral") == "Y" or _t(sl, "n:isNonCashCollateral") == "Y"
        )
        payoff = _t(e, "n:payoffProfile")
        other = e.find("n:derivativeInfo", NS) is not None or (payoff != "" and payoff != "Long")
        name = _clean(_t(e, "n:name")) or _clean(_t(e, "n:title")) or "(unnamed)"
        rows.append(
            {
                "line_no": i,
                "name": name,
                "cusip": _clean(_t(e, "n:cusip")),
                "isin": isin_el.get("value") if isin_el is not None else None,
                "value_cents": to_cents(_t(e, "n:valUSD")),
                "bucket": "lending_collateral"
                if collateral
                else ("other" if other else "included"),
                "weight": None,
                "asset_category": _clean(_t(e, "n:assetCat")),
                "issuer_category": _clean(_t(e, "n:issuerCat"))
                or (cond.get("issuerCat") if cond is not None else None),
                "country": _clean(_t(e, "n:invCountry")),
                "maturity_date": _clean(_t(e, "n:debtSec/n:maturityDt")),
                "payoff_profile": _clean(payoff),
                "child_series_id": None,
            }
        )
    denom = sum(r["value_cents"] for r in rows if r["bucket"] != "lending_collateral")
    warnings: list[str] = []
    other_w = 0.0
    if denom > 0:
        for r in rows:
            if r["bucket"] != "lending_collateral":
                r["weight"] = r["value_cents"] / denom
        other_w = sum(r["weight"] for r in rows if r["bucket"] == "other")
    else:
        warnings.append("non-positive total value; weights not computed")
    return ParsedFiling(series_id, period, rows, other_w, to_cents(net) if net else None, warnings)


# --- finding and storing ---------------------------------------------------------------
def list_feed(http: HttpClient, series_id: str, count: int = 10) -> list[tuple[str, str]]:
    """(accession, filing date), newest first, for one series. Empty when it has no filings."""
    r = http.get(
        FEED_URL,
        params={
            "action": "getcompany", "CIK": series_id, "type": "NPORT-P", "dateb": "",
            "owner": "include", "count": str(count), "output": "atom",
        },
    )  # fmt: skip
    if not r.ok:
        raise FetchError(f"SEC filing list for {series_id}: HTTP {r.status}", r.status)
    acc = re.findall(r"<accession-number>([^<]+)</accession-number>", r.text)
    dates = re.findall(r"<filing-date>([^<]+)</filing-date>", r.text)
    return list(zip(acc, dates, strict=False))


def fetch_filing_xml(http: HttpClient, cik: str, accession: str) -> bytes:
    url = ARCHIVE.format(cik=str(int(cik)), acc=accession.replace("-", ""))
    r = http.get(url)
    if not r.ok:
        raise FetchError(f"N-PORT {accession}: HTTP {r.status}", r.status)
    return r.content


def store(repo: Repo, parsed: ParsedFiling, accession: str) -> int:
    """Store a parsed filing. A period already held is kept as it is (never overwritten)."""
    have = repo.get_filing(parsed.series_id, parsed.period_date)
    if have is not None:
        return int(have["filing_id"])
    fid = repo.insert_filing(parsed.series_id, parsed.period_date, accession, parsed.other_weight)
    repo.insert_holdings(fid, parsed.holdings)
    repo.commit()
    return fid


class NPortStore:
    """Finds filings through the network once, then serves them from the database.

    A stored filing older than the lookup age is checked again. If that check fails for any
    reason the stored filing is used and nothing is stamped, so the next run tries again; the
    failure is counted in `freshness`. Only a fund with nothing stored can fail."""

    SEC = "sec.gov"

    def __init__(
        self, repo: Repo, http: HttpClient, max_age_days: int | None = None,
        freshness: Freshness | None = None,
    ):  # fmt: skip
        self.freshness = freshness or Freshness(max_age_days or 90)
        self.repo, self.http, self.max_age = repo, http, self.freshness.max_age
        self.label: str | None = None  # the ticker being expanded, for activity lines
        self.activity = None  # callable(text), set by sync
        self.last_refresh_failed = False
        self.no_filing: set[str] = set()  # SEC answered: no filing for this series, this run

    def new_run(self) -> None:
        self.no_filing.clear()

    def _marked(self, series_id: str) -> bool:
        """SEC said "no filing" for this series less than the lookup age ago."""
        return (at := self.repo.no_filing_mark(series_id)) is not None and self.freshness.is_fresh(
            at
        )

    def _fresh(self, row) -> bool:
        return self.freshness.is_fresh(row["fetched_at"])

    def refresh(self, series_id: str, cik: str):
        """Look for a newer filing of a fund whose newest stored one is stale, and stamp the
        newest as checked, but only when the check worked."""
        row = self.ensure(series_id, cik)
        if not self.last_refresh_failed:
            self.repo.mark_filing_checked(row["filing_id"])
        return row

    def ensure(self, series_id: str, cik: str, as_of: date | None = None):
        """The stored filing row to use. `as_of` None: the latest. Otherwise the newest filing
        whose period is on or before `as_of` (the one nearest the statement date)."""
        self.last_refresh_failed = False
        held = self.repo.list_filings(series_id)
        usable = None  # what is stored and would do, if the check cannot be made
        if as_of is None:
            if held and self._fresh(held[0]):
                return held[0]
            usable = held[0] if held else None
        else:
            for h in held:
                if h["period_date"] <= as_of.isoformat():
                    if self._fresh(h) or h is not held[0]:
                        return h
                    usable = h
                    break
        if self.freshness.host_down(self.SEC):  # three failures in a row: not asked again
            return self._use_stored(series_id, usable, None)
        if usable is None and (series_id in self.no_filing or self._marked(series_id)):
            raise FilingNotFound(f"no NPORT-P filing found for series {series_id}")
        if self.activity:
            self.activity(f"Fetching holdings for {self.label or series_id}...")
        try:
            feed = list_feed(self.http, series_id)
            self.freshness.success(self.SEC, series_id)  # the host answered
            for accession, _filed in feed:
                row = self.repo.get_filing_by_accession(accession)
                if row is None:
                    parsed = parse_nport(fetch_filing_xml(self.http, cik, accession))
                    store(self.repo, parsed, accession)
                    row = self.repo.get_filing(parsed.series_id, parsed.period_date)
                if as_of is None or row["period_date"] <= as_of.isoformat():
                    return row
        except Exception as e:  # any reason: no network, a status, a timeout, a bad answer
            return self._use_stored(series_id, usable, e)
        # The feed answered with no usable filing. A stored filing is never replaced by that:
        # use it, with or without a statement date (the newest one on or before the date).
        for h in held:
            if as_of is None or h["period_date"] <= as_of.isoformat():
                return h
        # SEC answered and has nothing for this fund: remember it for the lookup age. A failed
        # request never gets here (it raised above), so a failure is never remembered.
        self.no_filing.add(series_id)
        self.repo.mark_no_filing(series_id)
        raise FilingNotFound(f"no NPORT-P filing found for series {series_id}")

    def _use_stored(self, series_id: str, usable, exc: BaseException | None):
        if usable is None:  # nothing stored: this is the one lookup that can fail
            if exc is not None:
                self.freshness.failure(self.SEC, series_id, exc, stored=False, kind="filing")
                raise exc
            raise FilingNotFound(f"no stored filing for series {series_id}")
        self.last_refresh_failed = True
        self.freshness.failure(self.SEC, series_id, exc, kind="filing")
        self.freshness.used_stored(usable["fetched_at"])
        return usable
