"""Manual overrides and proxies from overrides.yaml."""

from __future__ import annotations

from ..config import Override
from ..models import UNKNOWN, Method
from .common import Part


def manual_parts(ov: Override, name: str) -> list[Part]:
    total = sum(r.weight for r in ov.rows)
    return [
        Part(
            weight=r.weight / total,
            asset_class=r.asset_class,
            method=Method.MANUAL,
            underlying_name=name,
            region=r.region or UNKNOWN,
            market_type=r.market_type or UNKNOWN,
            cap=r.cap or UNKNOWN,
            style=r.style or UNKNOWN,
            sector=r.sector or UNKNOWN,
            bond_type=r.bond_type or UNKNOWN,
            maturity_bucket=r.maturity_bucket or UNKNOWN,
            alt_type=r.alt_type,
            note=f"manual override ({ov.key}: {ov.value})",
            estimate=ov.status == "estimate",
        )
        for r in ov.rows
    ]
