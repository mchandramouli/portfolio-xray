"""Cap, style and US membership from reference ETFs (design: Classification by dimension).

Sets (stored in `reference_sets`, rebuilt when a reference ETF's filing refreshes):
- `us`                the holdings of a US total-market index fund (VTI). Region = US
- `cap:large|mid|small`   IVV, IJH, IJR
- `style:growth:<cap>` / `style:value:<cap>`   IVW/IVE (large), IJK/IJJ (mid), IJT/IJS (small)

A security's style is Growth if it is only in the growth set of its cap, Value if only in the
value set, Blend if it is in both or in neither. Cap falls back to market-cap breakpoints taken
from the reference sets themselves (the smallest large-cap and mid-cap members), not fixed
dollar amounts.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..db.repo import Repo
from ..figi import FigiResolver
from ..models import UNKNOWN
from ..sec.nport import NPortStore
from ..sec.tickers import TickerMap

US_SET = "us"
US_REFERENCE = "VTI"
COVERAGE = 1.0  # reference sets want every name; the funds are small enough
CAPS = {"IVV": "large", "IJH": "mid", "IJR": "small"}
STYLES = {
    "IVW": ("growth", "large"), "IVE": ("value", "large"),
    "IJK": ("growth", "mid"), "IJJ": ("value", "mid"),
    "IJT": ("growth", "small"), "IJS": ("value", "small"),
}  # fmt: skip
SET_FUNDS: dict[str, str] = {
    **{t: f"cap:{c}" for t, c in CAPS.items()},
    **{t: f"style:{s}:{c}" for t, (s, c) in STYLES.items()},
    US_REFERENCE: US_SET,
}


@dataclass(frozen=True)
class Placement:
    """What the reference sets say about one security."""

    us: bool
    cap: str  # Large | Mid | Small | Unknown
    style: str  # Growth | Value | Blend | Unknown


def build_sets(
    repo: Repo, nport: NPortStore, tickers: TickerMap, figi: FigiResolver, *, progress=None
) -> dict[str, int]:
    """Fetch each reference ETF's latest filing, resolve its names, rebuild its set."""
    sizes: dict[str, int] = {}
    for ticker, set_name in SET_FUNDS.items():
        fs = tickers.lookup(ticker)
        if fs is None:
            continue
        filing = nport.ensure(fs.series_id, fs.cik)
        rows = [dict(r) for r in repo.holdings_of(filing["filing_id"])]
        eq = [r for r in rows if r["asset_category"] == "EC" and r["bucket"] == "included"
              and r["issuer_category"] != "RF"]  # fmt: skip
        cb = (lambda i, n, t=ticker: progress(t, i, n)) if progress else None
        found = figi.resolve_rows([r for r in eq if not r["security_id"]], cb)
        repo.set_holding_securities(filing["filing_id"], {k: v for k, v in found.items() if v})
        members = {
            sid: filing["period_date"]
            for sid in (found.get(r["line_no"]) or r["security_id"] for r in eq)
            if sid
        }
        repo.replace_reference_set(set_name, members)
        repo.commit()
        sizes[set_name] = len(members)
    return sizes


def place(sets_of_security: set[str]) -> Placement:
    """Cap and style for one security from the names of the sets it belongs to."""
    s = sets_of_security
    caps = [c for c in ("large", "mid", "small") if f"cap:{c}" in s]
    if not caps:
        return Placement(US_SET in s, UNKNOWN, UNKNOWN)
    cap = caps[0]  # the funds do not overlap; if they ever do, the larger cap wins
    growth, value = f"style:growth:{cap}" in s, f"style:value:{cap}" in s
    style = "Blend" if growth == value else ("Growth" if growth else "Value")
    return Placement(US_SET in s, cap.capitalize(), style)


class ReferenceIndex:
    """Looks up many securities at once from the stored sets."""

    def __init__(self, repo: Repo):
        self.repo = repo
        self._cache: dict[str, Placement] = {}
        self._has = False

    @property
    def has_sets(self) -> bool:
        if not self._has:
            self._has = bool(self.repo.reference_set_names())
        return self._has

    def reset(self) -> None:
        """Forget cached placements (after the sets were rebuilt)."""
        self._cache.clear()
        self._has = False

    def placements(self, security_ids: list[str]) -> dict[str, Placement]:
        todo = [s for s in dict.fromkeys(security_ids) if s not in self._cache]
        if todo:
            got = self.repo.reference_sets_for(todo)
            for s in todo:
                self._cache[s] = place(got.get(s, set()))
        return {s: self._cache[s] for s in security_ids}

    def placement(self, security_id: str | None) -> Placement:
        if not security_id:
            return Placement(False, UNKNOWN, UNKNOWN)
        return self.placements([security_id])[security_id]


def breakpoints(repo: Repo) -> tuple[int | None, int | None]:
    """(large minimum, mid minimum): the smallest market caps seen in the large and mid
    reference sets. Used only for a security that is in no reference set."""
    return repo.set_min_market_cap("cap:large"), repo.set_min_market_cap("cap:mid")


def cap_from_breakpoints(market_cap: int | None, large_min: int | None, mid_min: int | None) -> str:
    if not market_cap or market_cap <= 0 or large_min is None or mid_min is None:
        return UNKNOWN
    if market_cap >= large_min:
        return "Large"
    return "Mid" if market_cap >= mid_min else "Small"
