"""Phase 2 classification: look-through rows, region order, bond types, direct bonds. Offline."""

from datetime import date
from decimal import Decimal

import pytest

from p2world import build_world
from portfolio_xray.classify import bonds
from portfolio_xray.exposure import rows_for
from portfolio_xray.models import Method, Position, SecurityType

ASOF = date(2026, 11, 29)


@pytest.fixture(scope="module")
def world():
    return build_world()


def pos(symbol=None, desc=None, value="10000", **kw):
    return Position(
        description=desc or symbol or "x", market_value=Decimal(value), symbol=symbol, **kw
    )


# --- bond types: the design table, one test per row ------------------------------------------
@pytest.mark.parametrize(
    ("issuer", "asset", "expected"),
    [
        ("UST", "DBT", "Treasury"),
        ("UST", "ABS-MBS", "Treasury"),
        ("USGSE", "ABS-MBS", "Agency MBS"),
        ("USGA", "ABS-MBS", "Agency MBS"),
        ("USGSE", "DBT", "Agency"),
        ("USGA", "DBT", "Agency"),
        ("MUN", "DBT", "Muni"),
        ("CORP", "DBT", "Corporate"),
        ("CORP", "ABS-MBS", "Securitized"),
        ("CORP", "ABS-CBDO", "Securitized"),
        ("NUSS", "DBT", "Foreign Government"),
        ("RF", "DBT", "Unknown"),
        (None, "DBT", "Unknown"),
    ],
)
def test_nport_bond_type_table(issuer, asset, expected):
    assert bonds.nport_bond_type(issuer, asset) == expected


def test_mortgage_pools_are_labelled_mortgage_not_long():
    assert bonds.nport_maturity_bucket("ABS-MBS", "2056-01-01", ASOF) == "Mortgage"
    assert bonds.nport_maturity_bucket("ABS-MBS", None, ASOF) == "Mortgage"
    assert bonds.nport_maturity_bucket("DBT", "2056-01-01", ASOF) == "Long"
    assert bonds.nport_maturity_bucket("DBT", "2027-01-01", ASOF) == "Short"
    assert bonds.nport_maturity_bucket("DBT", "2032-01-01", ASOF) == "Intermediate"
    assert bonds.nport_maturity_bucket("DBT", None, ASOF) == "Unknown"
    assert bonds.nport_maturity_bucket("DBT", "garbage", ASOF) == "Unknown"


def test_bond_region_from_country():
    assert bonds.nport_bond_region("US") == "US"
    assert bonds.nport_bond_region("GB") == "International"
    assert bonds.nport_bond_region(None) == "Unknown"


def test_bnd_look_through_has_every_bond_type_and_mortgage_label(world):
    repo, clf, _ = world
    c = clf.classify_position(pos("BND"), ASOF)
    assert all(p.method in (Method.LOOKTHROUGH, Method.FUND_LEVEL) for p in c.parts)
    types = {p.bond_type for p in c.parts if p.asset_class.endswith("Bonds")}
    assert {"Treasury", "Agency MBS", "Agency", "Muni", "Corporate", "Securitized"} <= types
    assert "Foreign Government" in types
    mbs = [p for p in c.parts if p.bond_type == "Agency MBS"]
    assert mbs and all(p.maturity_bucket == "Mortgage" for p in mbs)
    assert sum(p.weight for p in c.parts) == pytest.approx(1.0, abs=1e-12)


def test_bnd_rows_reconcile_to_the_cent_with_a_negative_other_row(world):
    _, clf, _ = world
    p = pos("BND", value="123456.79")
    c = clf.classify_position(p, ASOF)
    rows = rows_for(p, c, "2026-11-29")
    assert sum(r["value_cents"] for r in rows) == 12345679
    assert any(r["value_cents"] < 0 for r in rows)  # the netted short TBA row
    assert len(rows) < 200  # groups, not 16,000 bonds


def test_bond_fund_foreign_issuers_are_international_bonds(world):
    _, clf, _ = world
    c = clf.classify_position(pos("BND"), ASOF)
    intl = [p for p in c.parts if p.asset_class == "Intl Bonds"]
    assert intl and all(p.region == "International" for p in intl)


# --- region order for stocks ------------------------------------------------------------------
def test_chubb_linde_medtronic_are_us_through_the_reference_set(world):
    _, clf, _ = world
    c = clf.classify_position(pos("VOO"), ASOF)
    by = {p.underlying_name.upper(): p for p in c.parts if p.security_id}
    for key in ("CHUBB", "LINDE", "MEDTRONIC"):
        part = next(v for k, v in by.items() if key in k)
        assert part.region == "US" and part.asset_class == "US Equity", key


def test_foreign_name_in_an_international_fund_uses_filing_country(world):
    _, clf, _ = world
    c = clf.classify_position(pos("VXUS"), ASOF)
    intl = [p for p in c.parts if p.asset_class == "Intl Equity"]
    # recorded FIGI answers cover only the US names, so most foreign names are per-country tails
    tails = [p for p in intl if p.method == Method.FUND_LEVEL]
    assert len(tails) > 20 and {p.market_type for p in tails} >= {"Developed", "Emerging"}
    assert sum(p.weight for p in intl) > 0.9
    assert all(p.data_as_of == "2026-07-31" for p in c.parts)


def test_cap_and_style_come_from_reference_sets_for_voo_names(world):
    _, clf, _ = world
    c = clf.classify_position(pos("VOO"), ASOF)
    named = [p for p in c.parts if p.security_id]
    assert sum(1 for p in named if p.cap == "Large") / len(named) > 0.8
    assert {p.style for p in named} >= {"Growth", "Value", "Blend"}


# --- fund of funds, per-row dates, precedence ------------------------------------------------
def test_vffvx_rows_carry_their_own_filing_dates(world):
    _, clf, _ = world
    p = pos("VFFVX")
    c = clf.classify_position(p, ASOF)
    assert {x.data_as_of for x in c.parts} >= {"2026-09-30", "2026-07-31"}
    rows = rows_for(p, c, "2026-11-29")
    assert {r["data_as_of"] for r in rows} >= {"2026-09-30", "2026-07-31"}
    assert sum(r["value_cents"] for r in rows) == 1000000


def test_lookthrough_runs_before_fund_level_and_after_overrides(world):
    repo, clf, _ = world
    from portfolio_xray.config import Override, OverrideRow, Overrides

    c = clf.classify_position(pos("VOO"), ASOF)
    assert {p.method for p in c.parts} <= {Method.LOOKTHROUGH, Method.FUND_LEVEL}
    clf.overrides = Overrides(
        (Override("symbol", "VOO", rows=(OverrideRow("Cash"),), status="confirmed"),)
    )
    try:
        manual = clf.classify_position(pos("VOO"), ASOF)
        assert [p.method for p in manual.parts] == [Method.MANUAL]
    finally:
        clf.overrides = Overrides()


def test_alternatives_and_money_market_funds_are_never_looked_through(world):
    _, clf, _ = world
    assert clf.classify_position(pos("IAU"), ASOF).parts[0].asset_class == "Alternatives"
    assert clf.classify_position(pos("SPAXX"), ASOF).parts[0].asset_class == "Cash"


def test_proxy_to_a_fund_is_looked_through_and_marked_proxy(world):
    _, clf, _ = world
    from portfolio_xray.config import Override, Overrides

    clf.overrides = Overrides((Override("description", "PLAN S&P FUND", proxy="VOO"),))
    try:
        c = clf.classify_position(pos(desc="PLAN S&P FUND"), ASOF)
        assert {p.method for p in c.parts} == {Method.PROXY}
        assert len(c.parts) > 300
    finally:
        clf.overrides = Overrides()


def test_target_date_fund_is_no_longer_unclassified(world):
    _, clf, _ = world
    c = clf.classify_position(pos("VFFVX"), ASOF)
    assert c.review_reason is None
    assert {p.asset_class for p in c.parts} >= {"US Equity", "Intl Equity", "US Bonds"}


# --- directly held bonds and CDs ---------------------------------------------------------------
BOND_CASES = [
    # cusip, description, expected type, asset class
    ("912810FF0", "UNITED STATES TREAS NT", "Treasury", "US Bonds"),
    ("3130AEB25", "FEDERAL HOME LOAN BK", "Agency", "US Bonds"),
    ("010268CX6", "ALABAMA FED AID HWY", "Muni", "US Bonds"),
    ("00084EAJ7", "ABN AMRO BANK FLT", "Corporate", "US Bonds"),
    ("05491UBD9", "BBCMS 2018-C2 A5", "Securitized", "US Bonds"),
    ("01021NAA0", "SWEDISH EXPORT CREDIT", "Foreign Government", "Intl Bonds"),
    ("01F0206A2", "FNCL 2 10/13", "Agency MBS", "US Bonds"),
]


@pytest.mark.parametrize(("cusip", "desc", "btype", "klass"), BOND_CASES)
def test_directly_held_bond_is_identified_through_openfigi(world, cusip, desc, btype, klass):
    _, clf, _ = world
    c = clf.classify_position(pos(desc=desc, cusip=cusip, security_type=SecurityType.BOND), ASOF)
    part = c.parts[0]
    assert part.bond_type == btype and part.asset_class == klass, part
    assert c.review_reason is None
    assert "OpenFIGI" in part.note or "description" in part.note


def test_a_bond_the_text_cannot_type_is_typed_by_openfigi(world):
    _, clf, _ = world
    c = clf.classify_position(pos(desc="ABN AMRO BANK FLT", cusip="00084EAJ7"), ASOF)
    assert c.parts[0].bond_type == "Corporate" and "OpenFIGI" in c.parts[0].note


def test_directly_held_mortgage_pool_is_labelled_mortgage(world):
    _, clf, _ = world
    c = clf.classify_position(pos(desc="FNCL 2 10/13", cusip="01F0206A2"), ASOF)
    assert c.parts[0].maturity_bucket == "Mortgage"


def test_cd_is_recognised_from_its_description(world):
    _, clf, _ = world
    c = clf.classify_position(pos(desc="BRKD CD ALLY BK 4.5% 06/15/2027"), ASOF)
    part = c.parts[0]
    assert part.bond_type == "CD" and part.asset_class == "US Bonds"
    assert part.maturity_bucket == "Short"


def test_bond_with_an_unknown_cusip_stays_unclassified_at_full_value(world):
    _, clf, _ = world
    c = clf.classify_position(pos(desc="MYSTERY NOTE", cusip="000000AA1"), ASOF)
    assert c.review_reason and c.parts[0].asset_class == "Unclassified"


def test_figi_is_asked_once_per_cusip(world):
    _, clf, stub = world
    clf.classify_position(pos(desc="T NOTE", cusip="912810FF0"), ASOF)
    n = stub.requests
    clf.classify_position(pos(desc="T NOTE", cusip="912810FF0"), ASOF)
    assert stub.requests == n


def test_bond_type_from_figi_sector_and_name():
    f = bonds.bond_type_from_figi
    assert f("Muni", "X") == "Muni" and f("Corp", "X") == "Corporate"
    assert f("Govt", "T 5 1/4 11/15/28") == "Treasury"
    assert f("Govt", "FHLB 3 1/4 06/09/28") == "Agency"
    assert f("Govt", "SEK 4 1/4 02/01/29") == "Foreign Government"
    assert f("Mtge", "FNCL 2 10/13") == "Agency MBS"
    assert f("Mtge", "BBCMS 2018-C2 A5") == "Securitized"
    assert f("Equity", "APPLE") == "Unknown" and f(None, None) == "Unknown"
