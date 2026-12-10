from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.models import SecurityType
from portfolio_xray.sources import registry
from portfolio_xray.sources.wellsfargo import SHEET, WellsFargoXls, section_type
from portfolio_xray.sources.xls_base import split_sections, strip_footnote

FIX = Path(__file__).parent / "fixtures/brokers/wellsfargo/WFA_Portfolio_Positions_112926_2141.xls"


def test_fixture_details():
    (s,) = WellsFargoXls.parse(FIX)
    assert len(s.positions) == 6 and s.incomplete_reasons == ()
    assert s.account_id == "1234" and s.label_hint == "Test Brokerage"
    assert s.statement_date == date(2026, 11, 27) and s.stated_total == Decimal("228493.13")
    cash = [p for p in s.positions if p.security_type is SecurityType.CASH]
    assert len(cash) == 1 and cash[0].description.startswith("Bank Deposit Sweep")
    assert cash[0].description == cash[0].description.strip() and "  " not in cash[0].description
    assert cash[0].symbol is None and cash[0].market_value == Decimal("16.15")
    etfs = [p for p in s.positions if p.security_type is SecurityType.ETF]
    assert sorted(p.symbol for p in etfs) == ["SGOV", "VGIT", "VTEB", "VTI", "VXUS"]
    sgov = next(p for p in etfs if p.symbol == "SGOV")
    assert sgov.price == Decimal("100.71") and sgov.market_value == Decimal("74272.11")
    assert sgov.quantity == Decimal("737.485") and sgov.cost_basis == Decimal("74208.04")
    assert all("1234" not in repr(p.raw) for p in s.positions)


def test_detected_by_content_not_extension(tmp_path):
    copy = tmp_path / "positions.dat"
    copy.write_bytes(FIX.read_bytes())
    assert registry.detect(copy) is WellsFargoXls
    csv = tmp_path / "a.xls"
    csv.write_text("description,market_value\nA,1\n")
    assert not WellsFargoXls.detect(csv)
    assert registry.detect(csv).id == "generic"


def test_other_csv_plugins_do_not_claim_the_workbook():
    assert [c.id for c in registry.detect_all(FIX)] == ["wellsfargo"]


def test_split_sections_with_different_columns_and_footnotes():
    grid = [
        ["Cash"], ["Description", "Market Value"], ["Sweep", 1.5], ["Total Cash", 1.5], [],
        ["Stocks"], ["Description", "Symbol", "Market Value", "Total Cost1"],
        ["ACME", "ACM", 10.0, 8.0], ["Total Stocks", "", 10.0, 8.0], [],
        ["Total Portfolio"],
    ]  # fmt: skip
    a, b = split_sections(grid)
    assert (a.name, list(a.columns)) == ("Cash", ["Description", "Market Value"])
    assert list(b.columns) == ["Description", "Symbol", "Market Value", "Total Cost"]
    assert b.rows == [["ACME", "ACM", 10.0, 8.0]] and b.total_row[2] == 10.0


@pytest.mark.parametrize(
    "raw,want",
    [("Total Cost1", "Total Cost"), ("Unrealized Gain/Loss ($)1", "Unrealized Gain/Loss ($)"),
     ("52 Week High/Low", "52 Week High/Low"), ("Today's Change (%)", "Today's Change (%)"),
     ("Market Value", "Market Value")],
)  # fmt: skip
def test_strip_footnote(raw, want):
    assert strip_footnote(raw) == want


def test_unknown_section_is_imported_as_other():
    assert section_type("Options") is SecurityType.OTHER
    assert section_type("ETFs") is SecurityType.ETF


def test_total_mismatch_marks_reasons(monkeypatch):
    grids = {
        SHEET: [
            ["Priced as of  Close on 01/31/2026"], ["Nick Name: Mine"],
            ["Account Number: *9876"], [],
            ["ETFs"], ["Description", "Symbol", "Market Value"],
            ["FUND A", "AAA", 100.0], ["Total ETFs", "", 90.0], [],
            ["Total Portfolio"], ["", "Market Value"], ["Total Portfolio", 90.0],
        ]
    }  # fmt: skip
    (s,) = WellsFargoXls.parse_grids(grids, Path("x.xls"))
    assert len(s.incomplete_reasons) == 2
    assert "section 'ETFs'" in s.incomplete_reasons[0] and "portfolio" in s.incomplete_reasons[1]
    assert s.statement_date == date(2026, 1, 31)


def test_unknown_section_columns_need_only_description_and_value():
    grids = {
        SHEET: [
            ["Priced as of  Close on 01/31/2026"], ["Account Number: *9876"], [],
            ["Options"], ["Description", "Market Value"], ["CALL X", 5.0], ["Total Options", 5.0],
            [], ["Total Portfolio"], ["", "Market Value"], ["Total Portfolio", 5.0],
        ]
    }  # fmt: skip
    (s,) = WellsFargoXls.parse_grids(grids, Path("x.xls"))
    assert s.incomplete_reasons == ()
    assert s.positions[0].security_type is SecurityType.OTHER and s.positions[0].symbol is None


def test_date_falls_back_to_filename():
    grids = {
        SHEET: [["Account Number: *1"], [], ["Cash"], ["Description", "Market Value"], ["S", 1.0]]
    }
    (s,) = WellsFargoXls.parse_grids(grids, Path("WFA_Portfolio_Positions_112926_2141.xls"))
    assert s.statement_date == date(2026, 11, 29)
