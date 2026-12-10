"""Fund-level classification: category lookup table, asset-class and sector splits."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import UNKNOWN, AssetClass, FundInfo, Method
from .common import Part, sector_name


@dataclass(frozen=True)
class Cat:
    kind: str  # equity | bond | cash | alt | mixed
    region: str = UNKNOWN  # equity: "US" | "International"
    market_type: str = UNKNOWN
    cap: str = UNKNOWN
    style: str = UNKNOWN
    sector: str = UNKNOWN
    bond_region: str = "US"  # bond: "US" | "International"
    bond_type: str = UNKNOWN
    maturity: str = UNKNOWN
    alt_type: str | None = None


def _build() -> dict[str, Cat]:
    t: dict[str, Cat] = {}
    for cap_label, cap in (("Large", "Large"), ("Mid-Cap", "Mid"), ("Small", "Small")):
        for style in ("Value", "Blend", "Growth"):
            t[f"{cap_label} {style}"] = Cat("equity", "US", cap=cap, style=style)
    for style in ("Value", "Blend", "Growth"):
        t[f"Foreign Large {style}"] = Cat("equity", "International", cap="Large", style=style)
        t[f"Foreign Small/Mid {style}"] = Cat("equity", "International", cap="Small", style=style)
    emerging = ("Diversified Emerging Mkts", "China Region", "India Equity", "Latin America Stock")
    for n in emerging:
        t[n] = Cat("equity", "International", market_type="Emerging")
    for n in (
        "Europe Stock",
        "Japan Stock",
        "Pacific/Asia ex-Japan Stk",
        "Diversified Pacific/Asia",
    ):
        t[n] = Cat("equity", "International", market_type="Developed")
    t["Miscellaneous Region"] = Cat("equity", "International")
    sectors = {
        "Technology": "Technology", "Health": "Healthcare", "Financial": "Financial Services",
        "Real Estate": "Real Estate", "Utilities": "Utilities",
        "Communications": "Communication Services",
        "Consumer Cyclical": "Consumer Cyclical", "Consumer Defensive": "Consumer Defensive",
        "Industrials": "Industrials", "Equity Energy": "Energy", "Natural Resources": "Energy",
    }  # fmt: skip
    for n, s in sectors.items():
        t[n] = Cat("equity", "US", sector=s)
    t["Global Real Estate"] = Cat("mixed")
    # bonds
    plain_bonds = {
        "Ultrashort Bond": "Short", "Short-Term Bond": "Short",
        "Intermediate Core Bond": "Intermediate", "Intermediate Core-Plus Bond": "Intermediate",
        "Long-Term Bond": "Long",
    }  # fmt: skip
    for n, mat in plain_bonds.items():
        t[n] = Cat("bond", maturity=mat)
    t["Short Government"] = Cat("bond", bond_type="Treasury", maturity="Short")
    t["Intermediate Government"] = Cat("bond", bond_type="Treasury", maturity="Intermediate")
    t["Long Government"] = Cat("bond", bond_type="Treasury", maturity="Long")
    t["Inflation-Protected Bond"] = Cat("bond", bond_type="Treasury")
    t["Short-Term Inflation-Protected Bond"] = Cat("bond", bond_type="Treasury", maturity="Short")
    t["Corporate Bond"] = Cat("bond", bond_type="Corporate")
    t["High Yield Bond"] = Cat("bond", bond_type="Corporate")
    t["Multisector Bond"] = Cat("bond")
    t["Bank Loan"] = Cat("bond", bond_type="Corporate")
    t["Emerging Markets Bond"] = Cat(
        "bond", bond_region="International", bond_type="Foreign Government"
    )
    t["Muni National Short"] = Cat("bond", bond_type="Muni", maturity="Short")
    t["Muni National Interm"] = Cat("bond", bond_type="Muni", maturity="Intermediate")
    t["Muni National Long"] = Cat("bond", bond_type="Muni", maturity="Long")
    # cash
    t["Money Market-Taxable"] = Cat("cash")
    t["Money Market - Taxable"] = Cat("cash")
    t["Money Market-Tax-Free"] = Cat("cash")
    # alternatives
    alts = {
        "Commodities Broad Basket": "Commodities", "Commodities Focused": "Commodities",
        "Commodities Agriculture": "Commodities", "Commodities Energy": "Commodities",
        "Commodities Precious Metals": "Precious Metals",
        "Equity Precious Metals": "Precious Metals",
        "Digital Assets": "Crypto", "Trading--Digital Assets": "Crypto",
        "Multistrategy": "Multistrategy", "Long-Short Equity": "Long-Short / Market Neutral",
        "Equity Market Neutral": "Long-Short / Market Neutral",
        "Systematic Trend": "Managed Futures", "Managed Futures": "Managed Futures",
        "Options Trading": "Multistrategy", "Event Driven": "Multistrategy",
    }  # fmt: skip
    for n, a in alts.items():
        t[n] = Cat("alt", alt_type=a)
    return t


CATEGORY_TABLE: dict[str, Cat] = _build()

# Prefix families: any state or sub-variant of these maps the same way.
_PREFIXES = (
    ("Muni ", Cat("bond", bond_type="Muni")),
    ("Money Market", Cat("cash")),
)
# Mixed-region categories cannot be placed in US or international without look-through.
_MIXED = re.compile(
    r"^(Target-Date|Target Date|Allocation|Moderate|Conservative|Aggressive|World|Global|"
    r"Tactical|Convertibles|Retirement Income)",
    re.I,
)


def lookup_category(category: str | None) -> Cat | None:
    """The table entry, `mixed` for allocation and world funds, None when unknown."""
    if not category or not category.strip():
        return None
    c = category.strip()
    if c in CATEGORY_TABLE:
        return CATEGORY_TABLE[c]
    for prefix, cat in _PREFIXES:
        if c.startswith(prefix):
            return cat
    if _MIXED.match(c):
        return Cat("mixed")
    return None


# built-in symbol table for trusts the provider may not know or categorize
ALT_SYMBOLS: dict[str, str] = {
    "IAU": "Precious Metals", "GLD": "Precious Metals", "GLDM": "Precious Metals",
    "SGOL": "Precious Metals", "SLV": "Precious Metals", "IAUM": "Precious Metals",
    "IBIT": "Crypto", "FBTC": "Crypto", "GBTC": "Crypto", "ARKB": "Crypto", "BITB": "Crypto",
    "ETHA": "Crypto", "ETHE": "Crypto",
}  # fmt: skip

_ALT_WORDS = (
    (re.compile(r"COMMOD", re.I), "Commodities"),
    (re.compile(r"LONG[- /]SHORT", re.I), "Long-Short / Market Neutral"),
    (re.compile(r"MARKET[- ]NEUTRAL", re.I), "Long-Short / Market Neutral"),
    (re.compile(r"MANAGED FUTURES", re.I), "Managed Futures"),
    (re.compile(r"BITCOIN|ETHEREUM|CRYPTO", re.I), "Crypto"),
    (re.compile(r"\bGOLD\b|PRECIOUS METAL", re.I), "Precious Metals"),
)


def alt_type_from_text(symbol: str | None, description: str) -> str | None:
    if symbol and symbol.upper() in ALT_SYMBOLS:
        return ALT_SYMBOLS[symbol.upper()]
    for rx, alt in _ALT_WORDS:
        if rx.search(description):
            return alt
    return None


def _asset_class_for_equity(region: str) -> str:
    return AssetClass.US_EQUITY.value if region == "US" else AssetClass.INTL_EQUITY.value


NOISE = 0.01  # a stock slice under 1% of a bond fund is folded into bonds


def _splits(info: FundInfo, cat: Cat) -> dict[str, float]:
    """Fractions by slice, summing to 1. With no asset-class data the fund is wholly its kind."""
    a = info.asset_classes
    raw = {
        "stock": a.get("stockPosition", 0.0) + a.get("preferredPosition", 0.0)
        + a.get("convertiblePosition", 0.0),
        "bond": a.get("bondPosition", 0.0),
        "cash": a.get("cashPosition", 0.0),
        "other": a.get("otherPosition", 0.0),
    }  # fmt: skip
    if cat.kind == "bond":  # a bond fund's cash is short paper it holds: counted as bonds
        raw["bond"] += raw.pop("cash")
        if raw["stock"] < NOISE:  # a sliver of stock in a bond fund is reporting noise
            raw["bond"] += raw.pop("stock")
    raw = {k: v for k, v in raw.items() if v and v > 0}
    total = sum(raw.values())
    if total <= 0:
        return {{"equity": "stock", "bond": "bond", "cash": "cash"}.get(cat.kind, "other"): 1.0}
    return {k: v / total for k, v in raw.items()}


def _sector_parts(info: FundInfo) -> list[tuple[str, float]]:
    ws: dict[str, float] = {}
    for k, v in info.sector_weightings.items():
        if v and v > 0:
            name = sector_name(k)
            ws[name] = ws.get(name, 0.0) + v
    total = sum(ws.values())
    return [(n, v / total) for n, v in ws.items()] if total > 0 else [(UNKNOWN, 1.0)]


def fund_level_parts(
    info: FundInfo,
    cat: Cat,
    name: str,
    security_id: str | None,
    method: Method = Method.FUND_LEVEL,
    note: str | None = None,
) -> list[Part]:
    """Rows for one fund, summing to weight 1.

    * equity category: stock slice split by sector; bond slice -> US Bonds; other -> Other
    * bond category: bond and cash slices with the category's type and maturity; stock -> Other
    * Sector split assumes the same mix across slices (design); look-through removes that.
    """
    parts: list[Part] = []
    base = dict(method=method, underlying_name=name, security_id=security_id, note=note)
    for slice_name, w in _splits(info, cat).items():
        if slice_name == "stock" and cat.kind == "equity":
            sectors = [(cat.sector, 1.0)] if cat.sector != UNKNOWN else _sector_parts(info)
            for sector, sw in sectors:
                parts.append(
                    Part(
                        weight=w * sw, asset_class=_asset_class_for_equity(cat.region),
                        region=cat.region, cap=cat.cap, style=cat.style, sector=sector,
                        market_type="US" if cat.region == "US" else cat.market_type, **base,
                    )
                )  # fmt: skip
        elif slice_name == "bond":
            intl = cat.kind == "bond" and cat.bond_region == "International"
            parts.append(
                Part(
                    weight=w,
                    asset_class=AssetClass.INTL_BONDS.value if intl else AssetClass.US_BONDS.value,
                    region="International" if intl else "US",
                    bond_type=cat.bond_type if cat.kind == "bond" else UNKNOWN,
                    maturity_bucket=cat.maturity if cat.kind == "bond" else UNKNOWN,
                    **base,
                )
            )  # fmt: skip
        elif slice_name == "cash":
            parts.append(Part(weight=w, asset_class=AssetClass.CASH.value, **base))
        else:  # stock in a non-equity fund, or "other"
            parts.append(Part(weight=w, asset_class=AssetClass.OTHER.value, **base))
    return parts
