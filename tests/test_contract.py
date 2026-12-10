from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import portfolio_xray.sources  # noqa: F401  (registers plugins)
from contract import Case, check_contract
from portfolio_xray.sources import AmbiguousFormat, all_sources, detect, register_source

B = Path(__file__).parent / "fixtures" / "brokers"

CASES = {
    "generic": Case(
        "generic", B / "generic" / "template.csv", accounts=2, positions=4,
        total=Decimal("8675.55"), statement_date=None, raw_account_ids=("ACCT-0001", "ACCT-0002"),
    ),
    "fidelity": Case(
        "fidelity", B / "fidelity" / "Portfolio_Positions_Nov-29-2026.csv", accounts=1,
        positions=9, total=Decimal("1164341.83"), statement_date=date(2026, 11, 29),
        raw_account_ids=("12345",),
    ),
    "wealthscape": Case(
        "wealthscape", B / "wealthscape" / "Portfolio_Positions_Nov-29-2026_910PMET.csv",
        accounts=8, positions=206, total=Decimal("9454828.05"), statement_date=date(2026, 11, 29),
        raw_account_ids=("TSA-100685", "TSB-100959"),
    ),
    "wealthfront": Case(
        "wealthfront", B / "wealthfront" / "open-tax-lots-2026-11-29.csv", accounts=1,
        positions=99, total=Decimal("134965.02"), statement_date=date(2026, 11, 27),
        cash_included=False, raw_account_ids=("TS01",),
    ),
    "wellsfargo": Case(
        "wellsfargo", B / "wellsfargo" / "WFA_Portfolio_Positions_112926_2141.xls", accounts=1,
        positions=6, total=Decimal("228493.13"), statement_date=date(2026, 11, 27),
        raw_account_ids=(),
    ),
}  # fmt: skip


@pytest.mark.parametrize("name", CASES)
def test_contract(name):
    check_contract(CASES[name])


def test_every_registered_plugin_has_a_contract_case():
    assert set(all_sources()) == set(CASES)


def test_detect_ignores_extension_and_binary(tmp_path):
    p = tmp_path / "x.xls"
    p.write_bytes(b"\xd0\xcf\x11\xe0\x00\x00description,market_value\n")
    assert detect(p) is None
    t = tmp_path / "positions.txt"
    t.write_text("description,market_value\nX,1.00\n")
    assert detect(t).id == "generic"


def test_unknown_file_detects_nothing(tmp_path):
    t = tmp_path / "a.csv"
    t.write_text("foo,bar\n1,2\n")
    assert detect(t) is None
    assert detect(tmp_path / "missing.csv") is None


def test_duplicate_id_rejected():
    with pytest.raises(ValueError):
        register_source("generic")(type("Other", (), {}))


def test_equal_priority_matches_are_ambiguous(tmp_path):
    from portfolio_xray.sources import registry

    @register_source("_tmp_a")
    class A(registry.__dict__["_REGISTRY"]["generic"].__mro__[1]):  # CsvSource
        header_signature = frozenset({"zzz1"})

    @register_source("_tmp_b")
    class Bb(A):
        pass

    try:
        t = tmp_path / "a.csv"
        t.write_text("zzz1\n1\n")
        with pytest.raises(AmbiguousFormat):
            detect(t)
    finally:
        registry._REGISTRY.pop("_tmp_a")
        registry._REGISTRY.pop("_tmp_b")
