"""Look-through leaves -> classified parts.

Region (stocks), decided once per security, in this order (design):
  1. member of the US reference set -> US
  2. the filing's country (N-PORT)   3. the data provider's country
Cap and style: reference sets; then market-cap breakpoints taken from those sets; then the fund
category. Sector: the data provider by ticker; Unknown when there is no ticker.
Bonds: type, maturity and region come from the filing's issuer category, maturity date and country.
"""

from __future__ import annotations

from collections.abc import Callable

from ..db.repo import Repo
from ..lookthrough import Leaf, LookThroughResult
from ..models import UNKNOWN, AssetClass, FundInfo, Method, SecurityInfo
from . import fund_level
from .common import Part, sector_name
from .equity import US_LABEL, market_type_for, market_type_for_code
from .reference_sets import ReferenceIndex, breakpoints, cap_from_breakpoints

SecurityLookup = Callable[[str], SecurityInfo | None]


class LeafClassifier:
    def __init__(
        self,
        repo: Repo,
        reference: ReferenceIndex | None,
        security: SecurityLookup | None = None,
    ):
        self.repo, self.reference, self.security = repo, reference, security
        self._bp: tuple[int | None, int | None] | None = None
        self.progress: Callable[[str, int, int], None] | None = None

    def _breakpoints(self) -> tuple[int | None, int | None]:
        if self._bp is None:
            self._bp = breakpoints(self.repo)
        return self._bp

    def parts(
        self, result: LookThroughResult, fund: FundInfo | None, name: str, source_id: str | None
    ) -> list[Part]:
        cat = fund_level.lookup_category(fund.category) if fund else None
        placements = {}
        if self.reference is not None:
            ids = [lf.security_id for lf in result.leaves if lf.kind == "stock" and lf.security_id]
            placements = self.reference.placements(ids) if ids else {}
        self._prefetch_sectors(result)
        return [self._part(lf, cat, placements, fund) for lf in result.leaves]

    def _prefetch_sectors(self, result: LookThroughResult) -> None:
        """Ask the data provider for each stock's sector up front, so a cold start (about a
        third of a second per ticker) can report progress. Cached answers return at once."""
        if self.security is None:
            return
        ids = [lf.security_id for lf in result.leaves if lf.kind == "stock" and lf.security_id]
        tickers = []
        for sid in dict.fromkeys(ids):
            row = self.repo.get_security(sid)
            if row and row["ticker"]:
                tickers.append(row["ticker"])
        for i, t in enumerate(tickers, 1):
            self.security(t)
            if self.progress and (i % 25 == 0 or i == len(tickers)):
                self.progress("sector data", i, len(tickers))

    # --- one leaf ----------------------------------------------------------------------
    def _part(self, lf: Leaf, cat, placements, fund: FundInfo | None) -> Part:
        base = dict(
            weight=lf.weight, method=Method.LOOKTHROUGH, underlying_name=lf.name,
            data_as_of=lf.data_as_of,
        )  # fmt: skip
        if lf.kind == "stock":
            return self._stock(lf, cat, placements.get(lf.security_id or ""), base)
        if lf.kind == "tail":
            return self._tail(lf, cat, base)
        if lf.kind == "bond":
            return self._bond(lf, cat, base)
        if lf.kind == "cash":
            return Part(asset_class=AssetClass.CASH.value, **{**base, "underlying_name": lf.name})
        if lf.kind == "other":
            return Part(
                asset_class=AssetClass.OTHER.value, note="derivatives and short positions", **base
            )
        if lf.kind == "unresolved_fund":
            return Part(
                asset_class=AssetClass.UNCLASSIFIED.value,
                **{**base, "method": Method.UNCLASSIFIED},
                note="fund held by this fund; not looked through",
            )
        return Part(asset_class=AssetClass.OTHER.value, note="row type not classified", **base)

    def _stock(self, lf: Leaf, cat, placement, base) -> Part:
        info = None
        row = self.repo.get_security(lf.security_id) if lf.security_id else None
        if row and row["ticker"] and self.security is not None:
            info = self.security(row["ticker"])
        region, note = self._region(lf.country, placement, info)
        us = region == "US"
        cap = placement.cap if placement and placement.cap != UNKNOWN else UNKNOWN
        if cap == UNKNOWN and info and info.market_cap:
            cap = cap_from_breakpoints(info.market_cap, *self._breakpoints())
        if cap == UNKNOWN and cat is not None:
            cap = cat.cap
        style = placement.style if placement and placement.style != UNKNOWN else UNKNOWN
        if style == UNKNOWN:
            style = cat.style if cat is not None and cat.style != UNKNOWN else "Blend"
        return Part(
            asset_class=AssetClass.US_EQUITY.value if us else AssetClass.INTL_EQUITY.value,
            region=region,
            market_type=US_LABEL if us else self._market_type(lf.country, info),
            cap=cap, style=style, sector=sector_name(info.sector if info else None),
            security_id=lf.security_id, note=note, **base,
        )  # fmt: skip

    @staticmethod
    def _region(
        country: str | None, placement, info: SecurityInfo | None
    ) -> tuple[str, str | None]:
        if placement is not None and placement.us:
            return "US", None
        if country:
            if country.upper() == "US":
                return "US", None
            return "International", f"region from filing country ({country})"
        if info and info.country:
            if info.country == "United States":
                return "US", None
            return "International", f"region from provider country ({info.country})"
        return "US", "no country anywhere; counted as US"

    @staticmethod
    def _market_type(country: str | None, info: SecurityInfo | None) -> str:
        t = market_type_for_code(country)
        if t == UNKNOWN and info and info.country:
            t = market_type_for(info.country)
        return t

    def _tail(self, lf: Leaf, cat, base) -> Part:
        us = (lf.country or "").upper() == "US" or (not lf.country and cat and cat.region == "US")
        return Part(
            asset_class=AssetClass.US_EQUITY.value if us else AssetClass.INTL_EQUITY.value,
            region="US" if us else "International",
            market_type=US_LABEL if us else market_type_for_code(lf.country),
            cap=cat.cap if cat else UNKNOWN,
            style=cat.style if cat and cat.style != UNKNOWN else "Blend",
            sector=cat.sector if cat else UNKNOWN,
            note=f"{lf.count} names outside the resolved set, classified at fund level",
            **{**base, "method": Method.FUND_LEVEL, "underlying_name": f"Other ({lf.count} names)"},
        )  # fmt: skip

    def _bond(self, lf: Leaf, cat, base) -> Part:
        region = lf.region or UNKNOWN
        if region == UNKNOWN:  # no country: take it from the fund's category, else US
            region = cat.bond_region if cat is not None and cat.kind == "bond" else "US"
        intl = region == "International"
        label = " / ".join(x for x in (lf.bond_type, lf.maturity_bucket) if x and x != UNKNOWN)
        return Part(
            asset_class=AssetClass.INTL_BONDS.value if intl else AssetClass.US_BONDS.value,
            region=region, bond_type=lf.bond_type or UNKNOWN,
            maturity_bucket=lf.maturity_bucket or UNKNOWN,
            **{**base, "underlying_name": f"{label or 'Bonds'} ({region})"},
        )  # fmt: skip
