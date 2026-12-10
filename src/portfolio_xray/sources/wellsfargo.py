"""Wells Fargo Advisors positions workbook, .xls (see "Broker format notes" in build-spec.md)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..models import Position, SecurityType, Statement
from .parse import suggest_account_type
from .registry import register_source
from .xls_base import (
    Grid,
    Section,
    XlsSource,
    cell_decimal,
    cell_text,
    nonempty,
    split_sections,
    strip_footnote,
)

SHEET = "WFA_Positions"
_PRICED = re.compile(r"Priced as of\s+(?:Close on\s+)?(\d{1,2})/(\d{1,2})/(\d{4})")
_ACCOUNT = re.compile(r"Account Number:\s*\*?\s*(\w+)")
_NICK = re.compile(r"Nick Name:\s*(.*)")
_FILENAME = re.compile(r"_(\d{2})(\d{2})(\d{2})_\d{4}\.xls$", re.I)

_SECTION_TYPES = {
    "etfs": SecurityType.ETF,
    "stocks": SecurityType.STOCK,
    "mutual funds": SecurityType.MUTUAL_FUND,
    "fixed income": SecurityType.BOND,
    "cash/cash alternatives & margin": SecurityType.CASH,
}


def section_type(name: str) -> SecurityType:
    return _SECTION_TYPES.get(name.strip().lower(), SecurityType.OTHER)


def _title_lines(grid: Grid) -> list[str]:
    out = []
    for row in grid[:12]:
        f = nonempty(row)
        if len(f) == 1:
            out.append(cell_text(f[0][1]))
    return out


def _portfolio_total(grid: Grid) -> Decimal | None:
    """The `Total Portfolio` block: a title, a header row, then a row starting `Total Portfolio`."""
    for i, row in enumerate(grid):
        f = nonempty(row)
        if len(f) == 1 and cell_text(f[0][1]) == "Total Portfolio" and i + 2 < len(grid):
            names = {strip_footnote(cell_text(v)): c for c, v in nonempty(grid[i + 1])}
            data = grid[i + 2]
            col = names.get("Market Value")
            if col is not None and cell_text(data[0]) == "Total Portfolio":
                return cell_decimal(data[col])
    return None


@register_source("wellsfargo")
class WellsFargoXls(XlsSource):
    institution = "wellsfargo"

    @classmethod
    def match_grids(cls, grids: dict[str, Grid], path: Path) -> bool:
        grid = grids.get(SHEET)
        return grid is not None and any(_PRICED.search(t) for t in _title_lines(grid))

    @classmethod
    def parse_grids(cls, grids: dict[str, Grid], path: Path) -> list[Statement]:
        grid = grids.get(SHEET)
        if grid is None:
            raise ValueError("not a Wells Fargo Advisors workbook")
        titles = _title_lines(grid)

        statement_date, source = None, "none"
        for t in titles:
            m = _PRICED.search(t)
            if m:
                statement_date, source = date(int(m[3]), int(m[1]), int(m[2])), "file"
        if statement_date is None:  # the filename carries the download time, so only a fallback
            m = _FILENAME.search(Path(path).name)
            if m:
                statement_date, source = date(2000 + int(m[3]), int(m[1]), int(m[2])), "file"

        account_id = nickname = None
        for t in titles:
            if (m := _ACCOUNT.search(t)) and account_id is None:
                account_id = m[1]
            if (m := _NICK.search(t)) and nickname is None:
                nickname = m[1].strip() or None

        positions: list[Position] = []
        reasons: list[str] = []
        for sec in split_sections(grid):
            section_sum = Decimal(0)
            stype = section_type(sec.name)
            for row in sec.rows:
                desc = " ".join(cell_text(sec.get(row, "Description")).split())
                symbol = cell_text(sec.get(row, "Symbol")) or None
                if symbol in ("N/A", "Detail"):
                    symbol = None
                mv = cell_decimal(sec.get(row, "Market Value"))
                if mv is not None:
                    section_sum += mv
                positions.append(
                    Position(
                        description=desc or symbol or "(no description)",
                        market_value=mv,
                        symbol=symbol,
                        security_type=stype,
                        quantity=cell_decimal(sec.get(row, "Shares")),
                        price=cell_decimal(sec.get(row, "Last Price ($)")),
                        cost_basis=cell_decimal(sec.get(row, "Total Cost")),
                        raw={
                            "section": sec.name,
                            **{c: cell_text(sec.get(row, c)) for c in sec.columns},
                        },
                    )
                )
            stated = _section_total(sec)
            if stated is not None and stated != section_sum:
                reasons.append(f"section {sec.name!r}: parsed {section_sum}, file says {stated}")
            elif sec.total_row is None:
                reasons.append(f"section {sec.name!r}: no total row to reconcile against")

        stated_total = _portfolio_total(grid)
        parsed_total = sum((p.market_value for p in positions if p.market_value), Decimal(0))
        if stated_total is None:
            reasons.append("no Total Portfolio block to reconcile against")
        elif stated_total != parsed_total:
            reasons.append(f"portfolio: parsed {parsed_total}, file says {stated_total}")

        return [
            Statement(
                institution=cls.institution,
                source_id=cls.id,
                account_id=account_id,
                label_hint=nickname,
                account_type_hint=suggest_account_type(nickname),
                statement_date=statement_date,
                date_source=source,
                positions=tuple(positions),
                stated_total=stated_total,
                incomplete_reasons=tuple(reasons),
            )
        ]


def _section_total(sec: Section) -> Decimal | None:
    if sec.total_row is None:
        return None
    col = sec.columns.get("Market Value")
    if col is None or col >= len(sec.total_row):
        return None
    return cell_decimal(sec.total_row[col])
