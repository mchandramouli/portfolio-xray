"""One function maps a broker's symbol to the data provider's form.

`Position.symbol` keeps the broker's form. Brokers and providers disagree on share classes:
BRKB (Wealthscape), BRK.B (Wealthfront), BRK/B (OpenFIGI), BRK-B (Yahoo).
"""

from __future__ import annotations

from collections.abc import Mapping

# Broker forms that carry no separator. The user can extend this in overrides.yaml `aliases`.
BUILTIN_ALIASES: dict[str, str] = {
    "BRKA": "BRK-A",
    "BRKB": "BRK-B",
    "BFA": "BF-A",
    "BFB": "BF-B",
    "LENB": "LEN-B",
    "MOGA": "MOG-A",
    "HEIA": "HEI-A",
}


def normalize_symbol(symbol: str | None, aliases: Mapping[str, str] | None = None) -> str | None:
    """The Yahoo form of a broker symbol, or None when there is no symbol.

    Order: user aliases, built-in aliases, then separators (`.` `/` ` `) become `-`.
    """
    if not symbol:
        return None
    s = symbol.strip().upper().rstrip("*").strip()
    if not s:
        return None
    for table in (aliases or {}, BUILTIN_ALIASES):
        if s in table:
            return table[s].upper()
    for sep in ("/", ".", " "):
        s = s.replace(sep, "-")
    return s


def ticker_security_id(symbol: str | None, aliases: Mapping[str, str] | None = None) -> str | None:
    """The same security at two brokers gets one id."""
    n = normalize_symbol(symbol, aliases)
    return f"TICKER:{n}" if n else None
