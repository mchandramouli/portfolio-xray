from datetime import date
from decimal import Decimal

import pytest

from portfolio_xray.models import SecurityType
from portfolio_xray.sources.generic import GenericCsv
from portfolio_xray.sources.parse import money, number_text, strip_excel_formula


def test_generic_groups_accounts_and_reads_fields(tmp_path):
    from pathlib import Path

    path = Path(__file__).parent / "fixtures/brokers/generic/template.csv"
    s1, s2 = GenericCsv.parse(path)
    assert (s1.institution, s1.account_id, s1.label_hint, s1.account_type_hint) == (
        "acme bank", "ACCT-0001", "Joint", "taxable",
    )  # fmt: skip
    assert s1.statement_date == date(2026, 11, 20) and s1.date_source == "file"
    assert s2.statement_date is None and s2.date_source == "none"
    assert (
        s1.positions[2].cusip == "912828ZT0" and s1.positions[2].security_type is SecurityType.BOND
    )
    assert s2.positions[0].description == "Apple, Inc."


def test_generic_row_without_value_is_kept(tmp_path):
    p = tmp_path / "g.csv"
    p.write_text("description,market_value\nA,1.00\nB,\n")
    (s,) = GenericCsv.parse(p)
    assert [x.market_value for x in s.positions] == [Decimal("1.00"), None]


def test_generic_bad_number_raises(tmp_path):
    p = tmp_path / "g.csv"
    p.write_text("description,market_value\nA,abc\n")
    with pytest.raises(ValueError):
        GenericCsv.parse(p)


def test_generic_unknown_security_type_is_none(tmp_path):
    p = tmp_path / "g.csv"
    p.write_text("description,market_value,security_type\nA,1,Widget\nB,1,mutual fund\n")
    (s,) = GenericCsv.parse(p)
    assert [x.security_type for x in s.positions] == [None, SecurityType.MUTUAL_FUND]


@pytest.mark.parametrize(
    "text,want",
    [
        ("$1,360.30", "1360.30"), ("-$26.70", "-26.70"), ("+$12225.52", "12225.52"),
        ("(5.00)", "-5.00"), ("0.00%", "0.00"), ("-0.16%", "-0.16"), ("1,547.071", "1547.071"),
    ],
)  # fmt: skip
def test_money(text, want):
    assert money(text) == Decimal(want)


@pytest.mark.parametrize("text", ["", "  ", "N/A", "Detail", None, "--"])
def test_money_placeholders(text):
    assert money(text) is None


def test_excel_formula_and_number_text():
    assert strip_excel_formula('="PHILLIPS 66"') == "PHILLIPS 66"
    assert strip_excel_formula("PLAIN") == "PLAIN"
    assert (
        number_text(100.0) == "100"
        and number_text(5.0) == "5"
        and number_text(0.1) == "0.1"
        and number_text("") is None
    )
