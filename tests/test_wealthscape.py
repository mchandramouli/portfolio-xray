from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.models import SecurityType
from portfolio_xray.sources.wealthscape import HEADER, WealthscapeCsv

FIX = (
    Path(__file__).parent
    / "fixtures/brokers/wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv"
)


def test_fixture_details():
    by_acct = {s.account_id: s for s in WealthscapeCsv.parse(FIX)}
    assert len(by_acct) == 8 and by_acct["TSA-100685"].positions.__len__() == 75
    allp = [p for s in by_acct.values() for p in s.positions]
    phillips = next(p for p in allp if p.symbol == "PSX")
    assert phillips.description == "PHILLIPS 66" and phillips.market_value == Decimal("8716.32")
    assert phillips.price == Decimal("242.12000") and phillips.cost_basis == Decimal("3888.36")
    reit = next(p for p in allp if p.symbol == "PLD")
    assert reit.security_type is SecurityType.STOCK
    fund = next(p for p in allp if p.symbol == "DODGX")
    assert fund.security_type is SecurityType.MUTUAL_FUND
    assert next(p for p in allp if p.symbol == "AAPL" or p.symbol == "PSX").security_type is None
    assert all(s.account_type_hint is None for s in by_acct.values())  # Cash/Margin is not a type
    assert all(p.currency == "USD" for p in allp)


def test_cash_row_has_no_cost():
    allp = [p for s in WealthscapeCsv.parse(FIX) for p in s.positions]
    sweep = next(p for p in allp if p.symbol == "QPTRQ")
    assert sweep.cost_basis is None and sweep.market_value == Decimal("177.85")


def _file(tmp_path, rows, name="Portfolio_Positions_Dec-01-2026_100AMET.csv"):
    head = ",".join(f'"{h}"' for h in HEADER)
    lines = [head, *rows, "", '">>  Custodied by a Third Party"', '"disclaimer, with commas"']
    p = tmp_path / name
    p.write_bytes("\r\n".join(lines).encode("cp1252"))
    return p


def _row(acct="A-1", sym="ABC", desc="ABC CORP", value="$10.00", ccy="USD", typ="Common Stock/ETF"):
    f = [""] * 30
    f[1], f[2], f[3], f[5], f[6], f[7] = sym, acct, desc, "1.000", "$10.00", ccy
    f[10], f[11], f[27], f[29] = value, ccy, typ, sym
    return ",".join(f'"{x}"' for x in f)


def test_stops_at_first_short_line_and_reads_cp1252(tmp_path):
    p = _file(tmp_path, [_row(desc="CAF\xc9 INC"), _row(acct="A-2", value="-$26.70")])
    assert WealthscapeCsv.detect(p)
    a, b = WealthscapeCsv.parse(p)
    assert a.positions[0].description == "CAF\xc9 INC"
    assert b.positions[0].market_value == Decimal("-26.70")
    assert a.statement_date == date(2026, 12, 1)


def test_non_usd_currency_is_read_not_defaulted(tmp_path):
    (s,) = WealthscapeCsv.parse(_file(tmp_path, [_row(ccy="CAD")]))
    assert s.positions[0].currency == "CAD"


def test_no_date_in_filename(tmp_path):
    (s,) = WealthscapeCsv.parse(_file(tmp_path, [_row()], "export.csv"))
    assert s.statement_date is None and s.date_source == "none"


def test_other_layout_is_not_detected(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("Indicators,Security ID,Account Number\n")
    assert not WealthscapeCsv.detect(p)
    with pytest.raises(ValueError):
        WealthscapeCsv.parse(p)
