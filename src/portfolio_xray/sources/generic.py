"""The generic CSV template: the way to bring in anything without a dedicated plugin.

Columns (header names, any order; only description and market_value are required):
  institution, account, account_name, account_type, symbol, cusip, isin, description,
  security_type, quantity, price, market_value, currency, cost_basis, as_of
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from ..models import Position, SecurityType, Statement
from .csv_base import CsvSource
from .parse import mask, money
from .registry import register_source

TEMPLATE_HEADER = (
    "institution,account,account_name,account_type,symbol,cusip,isin,description,"
    "security_type,quantity,price,market_value,currency,cost_basis,as_of"
)


def _type(s: str) -> SecurityType | None:
    key = s.strip().upper().replace(" ", "_")
    return SecurityType(key) if key in SecurityType.__members__ else None


@register_source("generic")
class GenericCsv(CsvSource):
    institution = "generic"
    priority = 0
    header_signature = frozenset({"description", "market_value"})

    @classmethod
    def parse(cls, path: Path) -> list[Statement]:
        rows = cls.read_rows(path)
        h = cls.find_header(rows, cls.header_signature)
        names = [c.strip() for c in rows[h]]
        groups: dict[tuple[str, str], dict] = {}
        for line in rows[h + 1 :]:
            if not any(c.strip() for c in line):
                continue
            r = dict(zip(names, (c.strip() for c in line), strict=False))
            inst = (r.get("institution") or "generic").lower()
            acct = r.get("account") or r.get("account_name") or ""
            g = groups.setdefault(
                (inst, acct),
                {
                    "name": r.get("account_name"),
                    "type": r.get("account_type"),
                    "pos": [],
                    "dates": set(),
                },
            )
            raw = {k: v for k, v in r.items() if k != "account_name"}
            if "account" in raw:
                raw["account"] = mask(raw["account"])
            g["pos"].append(
                Position(
                    description=r.get("description") or r.get("symbol") or "(no description)",
                    market_value=money(r.get("market_value")),
                    symbol=r.get("symbol") or None,
                    cusip=r.get("cusip") or None,
                    isin=r.get("isin") or None,
                    security_type=_type(r.get("security_type", "")),
                    quantity=money(r.get("quantity")),
                    price=money(r.get("price")),
                    currency=r.get("currency") or "USD",
                    cost_basis=money(r.get("cost_basis")),
                    raw=raw,
                )
            )
            if r.get("as_of"):
                g["dates"].add(date.fromisoformat(r["as_of"]))
        out = []
        for (inst, acct), g in groups.items():
            d = max(g["dates"]) if g["dates"] else None
            out.append(
                Statement(
                    institution=inst,
                    source_id=cls.id,
                    account_id=acct or None,
                    label_hint=g["name"] or None,
                    account_type_hint=g["type"] or None,
                    statement_date=d,
                    date_source="file" if d else "none",
                    positions=tuple(g["pos"]),
                )
            )
        return out
