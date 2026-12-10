import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.sources.wealthfront import WealthfrontCsv

FIX = Path(__file__).parent / "fixtures/brokers/wealthfront/open-tax-lots-2026-11-29.csv"


def test_lots_are_summed_per_symbol():
    lots = list(csv.DictReader(FIX.read_text().split("\n", 1)[1].splitlines()))
    assert len(lots) == 193
    (s,) = WealthfrontCsv.parse(FIX)
    assert len(s.positions) == 99
    for p in s.positions:
        mine = [row for row in lots if row["Symbol"] == p.symbol]
        assert p.market_value == sum(Decimal(r["Market Value"]) for r in mine)
        assert p.quantity == sum(Decimal(r["Quantity"]) for r in mine)  # eight decimals kept
        assert p.cost_basis == sum(Decimal(r["Cost Basis"]) for r in mine)
        assert json.loads(p.raw["lots"]) == mine  # every lot, every column
    assert sum(len(json.loads(p.raw["lots"])) for p in s.positions) == 193


def test_snapshot_flags_and_dates():
    (s,) = WealthfrontCsv.parse(FIX)
    assert s.cash_included is False
    assert s.statement_date == date(2026, 11, 27) and s.date_source == "file"
    assert s.account_id == "TS01" and s.account_type_hint is None
    assert all(p.price is None and p.security_type is None for p in s.positions)


def _write(tmp_path, text):
    p = tmp_path / "lots.csv"
    p.write_text(text)
    return p


def test_small_file_with_quoted_comma_and_no_trailing_newline(tmp_path):
    p = _write(
        tmp_path,
        "XXXXAB12 as of 01/05/2026\n"
        "Symbol,Display Name,Date acquired,Cost Basis,Quantity,Market Value,Unrealized Gain/Loss\n"
        'AAPL,"Apple, Inc.",2026-01-01,10.00,0.50000001,12.34,2.34\n'
        'AAPL,"Apple, Inc.",2026-01-02,10.01,0.49999999,12.35,2.34',
    )
    assert WealthfrontCsv.detect(p)
    (s,) = WealthfrontCsv.parse(p)
    (pos,) = s.positions
    assert pos.description == "Apple, Inc." and pos.quantity == Decimal("1.00000000")
    assert pos.market_value == Decimal("24.69") and pos.cost_basis == Decimal("20.01")
    assert s.statement_date == date(2026, 1, 5)


def test_other_files_not_detected(tmp_path):
    p = _write(tmp_path, "Symbol,Display Name\nA,B\n")
    assert not WealthfrontCsv.detect(p)
    with pytest.raises(ValueError):
        WealthfrontCsv.parse(p)
