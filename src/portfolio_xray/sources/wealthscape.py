"""Wealthscape positions CSV (see "Broker format notes" in build-spec.md)."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..models import Position, SecurityType, Statement
from .csv_base import CsvSource
from .parse import mask, money, parse_mon_dd_yyyy, strip_excel_formula
from .registry import register_source

# Full ordered header. "Currency Code" appears nine times, so columns are read by position.
HEADER = (
    "Indicators,Security ID,Account Number,Security Description,Closing Quantity,"
    "Recent Quantity,Recent Price,Currency Code,Foreign Recent Price,Currency Code,"
    "Recent Market Value,Currency Code,Foreign Recent Market Value,Currency Code,Account Type,"
    "Cost,Currency Code,Foreign Cost,Currency Code,Gain/Loss,Currency Code,Foreign Gain/Loss,"
    "Currency Code,Change since last close (%),Foreign Change since last close (%),Currency,"
    "Shares With No Redemption Fees,Security Type,Shares With Redemption Fees,Symbol"
).split(",")
NCOLS = len(HEADER)


def _unique(names: list[str]) -> list[str]:
    """`Currency Code` appears nine times; repeats become `Currency Code (2)` and so on."""
    seen: dict[str, int] = {}
    out = []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return out


UNIQUE_HEADER = _unique(HEADER)
C_ACCOUNT, C_DESC, C_QTY, C_PRICE, C_CCY, C_VALUE, C_COST, C_TYPE, C_SYMBOL = (
    2, 3, 5, 6, 7, 10, 15, 27, 29,
)  # fmt: skip

_TYPES = {
    "Mutual Fund": SecurityType.MUTUAL_FUND,
    "Unit": SecurityType.STOCK,  # REITs
    "Common Stock/ETF": None,  # stock vs. ETF is decided from the data provider
}


@register_source("wealthscape")
class WealthscapeCsv(CsvSource):
    institution = "wealthscape"
    encoding = "cp1252"

    @classmethod
    def _detect(cls, path: Path) -> bool:
        rows = cls.head_rows(path)
        return bool(rows) and [c.strip() for c in rows[0]] == HEADER

    @classmethod
    def parse(cls, path: Path) -> list[Statement]:
        rows = list(csv.reader(io.StringIO(cls.read_text(path), newline="")))
        if not rows or [c.strip() for c in rows[0]] != HEADER:
            raise ValueError("not a Wealthscape positions file")
        statement_date = parse_mon_dd_yyyy(Path(path).name)
        groups: dict[str, list[Position]] = {}
        for r in rows[1:]:
            if len(r) != NCOLS:
                break  # the first line without 30 fields ends the data
            acct = r[C_ACCOUNT].strip()
            symbol = r[C_SYMBOL].strip() or r[1].strip() or None
            raw = dict(zip(UNIQUE_HEADER, (c.strip() for c in r), strict=True))
            raw[UNIQUE_HEADER[C_ACCOUNT]] = mask(acct)
            groups.setdefault(acct, []).append(
                Position(
                    description=strip_excel_formula(r[C_DESC]).strip() or symbol or "(none)",
                    market_value=money(r[C_VALUE]),
                    symbol=symbol,
                    security_type=_TYPES.get(r[C_TYPE].strip()),
                    quantity=money(r[C_QTY]),
                    price=money(r[C_PRICE]),
                    currency=r[C_CCY].strip() or "USD",
                    cost_basis=money(r[C_COST]),
                    raw=raw,
                )
            )
        return [
            Statement(
                institution=cls.institution,
                source_id=cls.id,
                account_id=acct,
                label_hint=None,
                account_type_hint=None,  # "Account Type" is Cash/Margin, not the account type
                statement_date=statement_date,
                date_source="file" if statement_date else "none",
                positions=tuple(pos),
            )
            for acct, pos in groups.items()
        ]
