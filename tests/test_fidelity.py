from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.models import SecurityType
from portfolio_xray.sources.fidelity import FidelityCsv, classify_symbol
from portfolio_xray.sources.parse import suggest_account_type

FIX = Path(__file__).parent / "fixtures/brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv"
HDR = "Account number,Account name,Symbol,Description,Quantity,Last price,Current value\r\n"


def _write(tmp_path, body, name="Portfolio_Positions_Oct-31-2026.csv"):
    p = tmp_path / name
    p.write_bytes(("﻿" + body).encode("utf-8"))
    return p


def test_fixture_details():
    (s,) = FidelityCsv.parse(FIX)
    assert len(s.positions) == 9 and s.date_source == "file"
    assert sum(1 for p in s.positions if p.symbol is None and p.cusip is None) == 6
    cusips = sorted(p.cusip for p in s.positions if p.cusip)
    assert cusips == ["09261F630", "59515R401", "92204U104"]
    assert (s.label_hint, s.account_type_hint) == ("ACME 401K PLAN", "401k")
    stable = next(p for p in s.positions if p.description == "STABLE VALUE ACCOUNT")
    assert stable.price == Decimal("10.4004") and stable.market_value == Decimal("73260.77")
    assert stable.cost_basis == Decimal("70439.95")
    assert all("12345" not in repr(p.raw) for p in s.positions)


def test_market_value_is_taken_from_file_not_computed():
    (s,) = FidelityCsv.parse(FIX)
    p = next(p for p in s.positions if p.cusip == "59515R401")
    assert p.market_value == Decimal("266074.21")


@pytest.mark.parametrize(
    "raw,want",
    [
        ("SPAXX**", ("SPAXX", None, SecurityType.MMF)),
        ("FDRXX", ("FDRXX", None, SecurityType.MMF)),
        ("VTI", ("VTI", None, None)),
        ("", (None, None, None)),
        ("09261F630", (None, "09261F630", None)),
        ("ABCDEFGHI", ("ABCDEFGHI", None, None)),  # nine letters, no digit: a symbol
    ],
)
def test_classify_symbol(raw, want):
    assert classify_symbol(raw) == want


def test_core_position_row_and_multiple_accounts(tmp_path):
    body = (
        HDR
        + "Z111,Individual,SPAXX**,HELD IN MONEY MARKET,,,$500.25\r\n"
        + 'Z111,Individual,VTI,VANGUARD TOTAL STOCK,10,$300.00,"$3000.00"\r\n'
        + "Z222,Roth IRA,FXAIX,FIDELITY 500 INDEX,2,$200.00,$400.00\r\n"
        + "\r\n"
        + '"Date downloaded Oct-31-2026 at 1:00 p.m ET"\r\n'
    )
    p = _write(tmp_path, body)
    assert FidelityCsv.detect(p)
    a, b = FidelityCsv.parse(p)
    assert (a.account_id, len(a.positions), b.account_type_hint) == ("Z111", 2, "Roth")
    mm = a.positions[0]
    assert mm.symbol == "SPAXX" and mm.security_type is SecurityType.MMF
    assert mm.market_value == Decimal("500.25") and mm.quantity is None
    assert a.statement_date == date(2026, 10, 31)


def test_date_falls_back_to_filename_then_none(tmp_path):
    body = HDR + "1,N,VTI,V,1,$1,$1\r\n"
    p = _write(tmp_path, body, "Portfolio_Positions_Sep-15-2026.csv")
    assert FidelityCsv.parse(p)[0].statement_date == date(2026, 9, 15)
    s = FidelityCsv.parse(_write(tmp_path, body, "export.csv"))[0]
    assert s.statement_date is None and s.date_source == "none"


def test_row_with_no_value_is_kept(tmp_path):
    p = _write(tmp_path, HDR + "1,N,VTI,V,1,$1,\r\n1,N,VOO,V2,1,$1,$2\r\n")
    (s,) = FidelityCsv.parse(p)
    assert [x.market_value for x in s.positions] == [None, Decimal(2)]


@pytest.mark.parametrize(
    "name,want",
    [
        ("ACME 401K PLAN", "401k"), ("ROTH IRA", "Roth"), ("Traditional IRA", "IRA"),
        ("My HSA", "HSA"), ("Individual", None), (None, None),
    ],
)  # fmt: skip
def test_suggest_account_type(name, want):
    assert suggest_account_type(name) == want
