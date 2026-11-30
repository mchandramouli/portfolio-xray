"""Shared contract suite for file plugins. Each plugin adds one `Case` in test_contract.py."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from portfolio_xray.models import Position, Statement
from portfolio_xray.sources import registry


@dataclass
class Case:
    source_id: str
    path: Path
    accounts: int
    positions: int
    total: Decimal
    statement_date: date | None
    cash_included: bool = True
    raw_account_ids: tuple[str, ...] = ()  # clear ids that must appear nowhere in the output


def check_contract(case: Case) -> list[Statement]:
    cls = registry.get_source(case.source_id)
    assert cls.detect(case.path), "plugin does not detect its own fixture"
    assert registry.detect(case.path) is cls, "auto-detect picks another plugin"

    statements = cls(case.path).fetch()
    assert statements == cls.parse(case.path), "parse is not deterministic"
    assert len(statements) == case.accounts
    positions = [p for s in statements for p in s.positions]
    assert len(positions) == case.positions, "rows dropped or invented"
    assert sum((s.total for s in statements), Decimal(0)) == case.total
    for s in statements:
        assert s.institution and s.source_id == case.source_id
        assert s.cash_included == case.cash_included
        if case.statement_date:
            assert s.statement_date == case.statement_date
        assert s.positions, "empty statement"
    for p in positions:
        assert isinstance(p, Position)
        for v in (p.market_value, p.quantity, p.price, p.cost_basis):
            assert v is None or isinstance(v, Decimal)
        assert p.description.strip()
    blob = repr(statements) + repr([p.raw for p in positions])
    for clear in case.raw_account_ids:
        assert clear not in blob, f"clear account number leaked: {clear[:2]}…"
    return statements
