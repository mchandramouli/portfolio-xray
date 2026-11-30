"""Direct stocks. Phase 1 heuristics: provider country for region, fixed cap breakpoints."""

from __future__ import annotations

from ..models import UNKNOWN, AssetClass, Method, SecurityInfo
from .common import Part, sector_name

LARGE_MIN = 10_000_000_000
MID_MIN = 2_000_000_000

DEVELOPED = {
    "Canada", "United Kingdom", "Ireland", "Switzerland", "Germany", "France", "Netherlands",
    "Japan", "Australia", "Singapore", "Bermuda", "Sweden", "Denmark", "Spain", "Italy", "Israel",
    "Hong Kong", "Norway", "Finland", "Belgium", "Luxembourg", "New Zealand", "Austria",
}  # fmt: skip
EMERGING = {
    "China", "India", "Brazil", "Mexico", "Taiwan", "South Korea", "South Africa", "Indonesia",
    "Thailand", "Malaysia", "Turkey", "Chile", "Colombia", "Peru", "Philippines", "Poland",
    "Saudi Arabia", "United Arab Emirates", "Argentina", "Greece",
}  # fmt: skip


def market_type_for(country: str | None) -> str:
    if country in DEVELOPED:
        return "Developed"
    if country in EMERGING:
        return "Emerging"
    return UNKNOWN


def cap_bucket(market_cap: int | None) -> str:
    if not market_cap or market_cap <= 0:
        return UNKNOWN
    if market_cap > LARGE_MIN:
        return "Large"
    if market_cap >= MID_MIN:
        return "Mid"
    return "Small"


def stock_part(info: SecurityInfo, description: str, security_id: str) -> Part:
    """Region comes from the provider's country, which puts some US-listed index members
    (Chubb, Linde, Medtronic) abroad until Phase 2's US reference set; hence `heuristic`."""
    country = info.country
    if not country:
        region, ac = UNKNOWN, AssetClass.US_EQUITY.value
        note = "no country from provider; counted as US Equity"
    elif country == "United States":
        region, ac, note = "US", AssetClass.US_EQUITY.value, None
    else:
        region, ac = "International", AssetClass.INTL_EQUITY.value
        note = f"region from provider country ({country})"
    return Part(
        weight=1.0,
        asset_class=ac,
        method=Method.HEURISTIC,
        underlying_name=info.name or description,
        security_id=security_id,
        region=region,
        market_type=market_type_for(country) if region == "International" else UNKNOWN,
        cap=cap_bucket(info.market_cap),
        style="Blend",
        sector=sector_name(info.sector),
        note=note,
    )
