"""Shared types for classification. A classifier returns weighted parts; exposure.py turns
weights into cents with largest-remainder rounding."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models import UNKNOWN, Method

SECTORS = {
    "technology": "Technology",
    "financial_services": "Financial Services",
    "healthcare": "Healthcare",
    "consumer_cyclical": "Consumer Cyclical",
    "consumer_defensive": "Consumer Defensive",
    "industrials": "Industrials",
    "energy": "Energy",
    "utilities": "Utilities",
    "realestate": "Real Estate",
    "real_estate": "Real Estate",
    "basic_materials": "Basic Materials",
    "communication_services": "Communication Services",
}
SECTOR_NAMES = set(SECTORS.values())


def sector_name(raw: str | None) -> str:
    """The provider's 11 names. Anything else is Unknown, never invented."""
    if not raw:
        return UNKNOWN
    if raw in SECTOR_NAMES:
        return raw
    return SECTORS.get(raw.strip().lower().replace(" ", "_"), UNKNOWN)


@dataclass(frozen=True)
class Part:
    weight: float  # share of the position's value; parts of one position sum to 1
    asset_class: str
    method: Method
    underlying_name: str
    security_id: str | None = None
    region: str = UNKNOWN
    market_type: str = UNKNOWN
    cap: str = UNKNOWN
    style: str = UNKNOWN
    sector: str = UNKNOWN
    bond_type: str = UNKNOWN
    maturity_bucket: str = UNKNOWN
    alt_type: str | None = None
    note: str | None = None
    estimate: bool = False  # from an override marked "estimate"
    data_as_of: str | None = None  # date of the filing this part came from (per row)


@dataclass(frozen=True)
class Classification:
    parts: tuple[Part, ...]
    review_reason: str | None = None  # set when the result is Unclassified
    notes: tuple[str, ...] = field(default=())
