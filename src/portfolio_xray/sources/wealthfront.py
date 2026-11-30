"""Wealthfront open tax lots CSV (see "Broker format notes" in build-spec.md)."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..models import Position, Statement
from .csv_base import CsvSource
from .parse import money
from .registry import register_source

_LINE1 = re.compile(r"^\s*XXXX(\w{1,8})\s+as of\s+(\d{1,2})/(\d{1,2})/(\d{4})\s*$")
HEADER = [
    "Symbol", "Display Name", "Date acquired", "Cost Basis", "Quantity", "Market Value",
    "Unrealized Gain/Loss",
]  # fmt: skip


@register_source("wealthfront")
class WealthfrontCsv(CsvSource):
    institution = "wealthfront"

    @classmethod
    def _detect(cls, path: Path) -> bool:
        lines = cls.read_text(path).splitlines()[:2]
        if len(lines) < 2 or not _LINE1.match(lines[0]):
            return False
        return [c.strip() for c in next(csv.reader([lines[1]]))] == HEADER

    @classmethod
    def parse(cls, path: Path) -> list[Statement]:
        text = cls.read_text(path)
        first, _, rest = text.partition("\n")
        m = _LINE1.match(first.strip("\r"))
        if not m:
            raise ValueError("not a Wealthfront tax lot file")
        account_id = m.group(1)
        statement_date = date(int(m.group(4)), int(m.group(2)), int(m.group(3)))

        rows = list(csv.reader(io.StringIO(rest, newline="")))
        if [c.strip() for c in rows[0]] != HEADER:
            raise ValueError("unexpected Wealthfront header")
        sums: dict[str, dict] = {}
        for line in rows[1:]:
            if not any(c.strip() for c in line):
                continue
            r = dict(zip(HEADER, (c.strip() for c in line), strict=False))
            g = sums.setdefault(
                r["Symbol"],
                {"name": r["Display Name"], "qty": Decimal(0), "mv": Decimal(0),
                 "cost": Decimal(0), "lots": [], "has_cost": False},
            )  # fmt: skip
            g["qty"] += money(r["Quantity"]) or Decimal(0)
            g["mv"] += money(r["Market Value"]) or Decimal(0)
            cost = money(r["Cost Basis"])
            if cost is not None:
                g["cost"] += cost
                g["has_cost"] = True
            g["lots"].append(r)
        positions = tuple(
            Position(
                description=g["name"] or sym,
                market_value=g["mv"],
                symbol=sym,
                quantity=g["qty"],
                price=None,  # the file has no price column
                cost_basis=g["cost"] if g["has_cost"] else None,
                raw={"symbol": sym, "lots": json.dumps(g["lots"])},  # every lot, as a JSON list
            )
            for sym, g in sums.items()
        )
        return [
            Statement(
                institution=cls.institution,
                source_id=cls.id,
                account_id=account_id,
                label_hint=None,
                account_type_hint=None,
                statement_date=statement_date,  # line 1, not the download date in the filename
                date_source="file",
                positions=positions,
                cash_included=False,
                notes=("tax lots summed per symbol; cash balance not in the file",),
            )
        ]
