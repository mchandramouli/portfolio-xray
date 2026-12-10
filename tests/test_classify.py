import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.classify import bonds, equity, fund_level
from portfolio_xray.classify.common import sector_name
from portfolio_xray.classify.precedence import Classifier
from portfolio_xray.config import Config, Override, OverrideRow, Overrides
from portfolio_xray.models import UNKNOWN, FundInfo, Position, SecurityInfo, SecurityType
from portfolio_xray.providers.yfinance_provider import YFinanceProvider

ASOF = date(2026, 11, 29)
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


def P(desc="X", symbol=None, value="1000", **kw):
    return Position(description=desc, symbol=symbol, market_value=Decimal(value), **kw)


@pytest.fixture
def clf():
    return Classifier(YFinanceProvider(RECORDED.get))


def check(c):
    assert abs(sum(p.weight for p in c.parts) - 1.0) < 1e-9, "parts must sum to 1"
    return c.parts


# --- precedence --------------------------------------------------------------------------
def test_manual_beats_everything(clf):
    ov = Overrides((Override("symbol", "VTI", rows=(OverrideRow("Cash"),)),))
    clf.overrides = ov
    (part,) = check(clf.classify_position(P(symbol="VTI"), ASOF))
    assert part.method == "manual" and part.asset_class == "Cash"


def test_manual_rows_are_normalized_by_weight(clf):
    ov = Overrides(
        (
            Override(
                "description", "MY FUND", rows=(OverrideRow("Cash", 1), OverrideRow("US Bonds", 3))
            ),
        )
    )
    clf.overrides = ov
    parts = check(clf.classify_position(P("my fund"), ASOF))
    assert [round(p.weight, 2) for p in parts] == [0.25, 0.75]


def test_proxy_classifies_as_the_proxy_at_own_value(clf):
    clf.overrides = Overrides((Override("description", "VANG 500 INDEX TRUST", proxy="VTI"),))
    c = clf.classify_position(P("VANG 500 INDEX TRUST", cusip="59515R401"), ASOF)
    parts = check(c)
    assert c.review_reason is None
    assert all(p.method == "proxy" and p.note == "proxy VTI" for p in parts)
    assert "US Equity" in {p.asset_class for p in parts}


def test_proxy_to_unclassifiable_fund_is_unclassified_not_dropped(clf):
    clf.overrides = Overrides((Override("description", "PLAN FUND", proxy="DVHIX"),))
    c = clf.classify_position(P("PLAN FUND"), ASOF)
    assert c.review_reason and "DVHIX" in c.review_reason
    assert check(c)[0].asset_class == "Unclassified"


def test_proxy_loop_and_depth_are_bounded(clf):
    clf.overrides = Overrides(
        (Override("symbol", "AAA", proxy="BBB"), Override("symbol", "BBB", proxy="AAA"))
    )
    assert check(clf.classify_position(P(symbol="AAA"), ASOF))[0].method == "unclassified"


# --- fund level ------------------------------------------------------------------------
def test_lookup_table_covers_every_category_in_the_sample_holdings():
    cats = {
        (v["fund"].get("overview_category") or v["info"].get("category"))
        for v in RECORDED.values()
        if v and v["fund"]
    } - {None}
    missing = [c for c in sorted(cats) if fund_level.lookup_category(c) is None]
    assert missing == []


@pytest.mark.parametrize(
    "category,kind,region,cap,style",
    [
        ("Large Blend", "equity", "US", "Large", "Blend"),
        ("Mid-Cap Growth", "equity", "US", "Mid", "Growth"),
        ("Small Value", "equity", "US", "Small", "Value"),
        ("Foreign Large Blend", "equity", "International", "Large", "Blend"),
        ("Foreign Large Growth", "equity", "International", "Large", "Growth"),
        ("Diversified Emerging Mkts", "equity", "International", UNKNOWN, UNKNOWN),
    ],
)
def test_equity_categories(category, kind, region, cap, style):
    c = fund_level.lookup_category(category)
    assert (c.kind, c.region, c.cap, c.style) == (kind, region, cap, style)
    assert (fund_level.lookup_category("Diversified Emerging Mkts").market_type) == "Emerging"


@pytest.mark.parametrize(
    "category,btype,maturity",
    [
        ("Intermediate Government", "Treasury", "Intermediate"),
        ("Ultrashort Bond", UNKNOWN, "Short"),
        ("Muni National Interm", "Muni", "Intermediate"),
        ("Muni California Long", "Muni", UNKNOWN),
        ("Short-Term Inflation-Protected Bond", "Treasury", "Short"),
        ("Multisector Bond", UNKNOWN, UNKNOWN),
    ],
)
def test_bond_categories(category, btype, maturity):
    c = fund_level.lookup_category(category)
    assert (c.kind, c.bond_type, c.maturity) == ("bond", btype, maturity)


@pytest.mark.parametrize(
    "category", ["Target-Date 2055", "Moderate Allocation", "World Large Stock"]
)
def test_mixed_categories_need_lookthrough(category):
    assert fund_level.lookup_category(category).kind == "mixed"


def test_unknown_or_empty_category_is_none():
    assert fund_level.lookup_category(None) is None and fund_level.lookup_category(" ") is None
    assert fund_level.lookup_category("Totally New Category") is None


def test_us_equity_fund_splits_by_asset_class_and_sector(clf):
    parts = check(clf.classify_position(P("VANGUARD TOTAL STOCK", "VTI"), ASOF))
    by = {}
    for p in parts:
        by.setdefault(p.asset_class, 0.0)
        by[p.asset_class] += p.weight
    assert by["US Equity"] > 0.9 and set(by) <= {"US Equity", "Cash", "Other", "US Bonds"}
    assert all(p.method == "fund_level" for p in parts)
    assert {p.sector for p in parts if p.asset_class == "US Equity"} <= set(
        sector_name(s) for s in ("technology", "healthcare", "energy", "utilities", "industrials",
                                 "financial_services", "consumer_cyclical", "consumer_defensive",
                                 "basic_materials", "communication_services", "realestate")
    )  # fmt: skip
    assert len({p.sector for p in parts if p.asset_class == "US Equity"}) > 5
    assert {p.region for p in parts if p.asset_class == "US Equity"} == {"US"}


def test_international_fund(clf):
    parts = check(clf.classify_position(P("VANGUARD TOTAL INTL", "VXUS"), ASOF))
    equity_parts = [p for p in parts if p.asset_class == "Intl Equity"]
    assert equity_parts and {p.region for p in equity_parts} == {"International"}


def test_bond_fund_has_no_equity_sectors(clf):
    parts = check(clf.classify_position(P("VANGUARD INTRMDT TRM", "VGIT"), ASOF))
    bond = [p for p in parts if p.asset_class == "US Bonds"]
    assert bond and bond[0].bond_type == "Treasury" and bond[0].maturity_bucket == "Intermediate"
    assert all(p.sector == UNKNOWN for p in parts)


def test_muni_fund(clf):
    parts = check(clf.classify_position(P("VANGUARD TAX EXEMPT", "VTEB"), ASOF))
    assert any(p.bond_type == "Muni" for p in parts)


@pytest.mark.parametrize("sym", ["SGOV", "GBIL", "FTSM"])
def test_ultrashort_treasury_funds_are_all_short_us_bonds(clf, sym):
    parts = check(clf.classify_position(P(sym, sym), ASOF))
    assert {(p.asset_class, p.maturity_bucket) for p in parts} == {("US Bonds", "Short")}


def test_muni_fund_is_all_muni(clf):
    parts = check(clf.classify_position(P("VTEB", "VTEB"), ASOF))
    assert {(p.asset_class, p.bond_type) for p in parts} == {("US Bonds", "Muni")}


def test_equity_fund_cash_slice_stays_cash():
    info = FundInfo(
        "Y", category="Large Blend", asset_classes={"stockPosition": 0.9, "cashPosition": 0.1}
    )
    parts = fund_level.fund_level_parts(info, fund_level.lookup_category("Large Blend"), "Y", None)
    assert {p.asset_class for p in parts} == {"US Equity", "Cash"}


def test_money_market_fund_stays_cash(clf):
    parts = check(clf.classify_position(P("WMPXX", "WMPXX"), ASOF))
    assert {p.asset_class for p in parts} == {"Cash"}


def test_fund_without_category_is_unclassified_at_full_value_and_queued(clf):
    c = clf.classify_position(P("ROCHESTER MUNI", "ORNYX", "5000"), ASOF)
    (part,) = check(c)
    assert part.asset_class == "Unclassified" and part.method == "unclassified"
    assert "no category" in c.review_reason


def test_no_asset_class_data_uses_the_category_kind():
    info = FundInfo("ZZZ", category="Large Blend", sector_weightings={"technology": 1.0})
    parts = fund_level.fund_level_parts(info, fund_level.lookup_category("Large Blend"), "Z", None)
    assert [(p.asset_class, p.sector, p.weight) for p in parts] == [
        ("US Equity", "Technology", 1.0)
    ]


def test_equity_fund_with_bond_slice():
    info = FundInfo(
        "Y", category="Large Blend", asset_classes={"stockPosition": 0.6, "bondPosition": 0.4}
    )
    parts = fund_level.fund_level_parts(info, fund_level.lookup_category("Large Blend"), "Y", None)
    assert sorted((p.asset_class, round(p.weight, 2)) for p in parts) == [
        ("US Bonds", 0.4), ("US Equity", 0.6),
    ]  # fmt: skip


# --- alternatives ----------------------------------------------------------------------
def test_alternatives_from_category(clf):
    (part,) = check(clf.classify_position(P("EMBARK COMMODITY", "ECSWX"), ASOF))
    assert (part.asset_class, part.alt_type) == ("Alternatives", "Commodities")
    (part,) = check(clf.classify_position(P("IBIT", "IBIT"), ASOF))
    assert part.alt_type == "Crypto"


def test_alternatives_from_symbol_table_when_the_provider_does_not_know_it():
    clf = Classifier(YFinanceProvider(lambda t: None))
    (part,) = check(clf.classify_position(P("ISHARES GOLD TRUST", "IAU"), ASOF))
    assert (part.asset_class, part.alt_type, part.method) == (
        "Alternatives",
        "Precious Metals",
        "heuristic",
    )


@pytest.mark.parametrize(
    "symbol,desc,alt",
    [
        ("GLD", "x", "Precious Metals"),
        (None, "AQR LONG-SHORT EQUITY FUND", "Long-Short / Market Neutral"),
        (None, "SOME BITCOIN TRUST", "Crypto"),
        (None, "PLAIN FUND", None),
    ],
)
def test_alt_type_from_text(symbol, desc, alt):
    assert fund_level.alt_type_from_text(symbol, desc) == alt


def test_reits_are_equity_not_alternatives(clf):
    (part,) = check(
        clf.classify_position(P("PROLOGIS INC. COM", "PLD", security_type=SecurityType.STOCK), ASOF)
    )
    assert part.asset_class == "US Equity" and part.sector == "Real Estate"


# --- direct stocks -----------------------------------------------------------------------
def test_direct_stock_is_heuristic_with_cap_and_provider_sector(clf):
    (part,) = check(clf.classify_position(P("APPLE INC", "AAPL"), ASOF))
    assert part.method == "heuristic" and part.asset_class == "US Equity"
    assert (part.region, part.cap, part.style) == ("US", "Large", "Blend")
    assert part.sector == "Technology" and part.security_id == "TICKER:AAPL"


def test_two_broker_forms_share_one_security_id(clf):
    a = check(clf.classify_position(P("BERKSHIRE", "BRKB"), ASOF))[0]
    b = check(clf.classify_position(P("BERKSHIRE", "BRK.B"), ASOF))[0]
    assert a.security_id == b.security_id == "TICKER:BRK-B"


def test_foreign_stock_uses_provider_country_and_says_so():
    info = SecurityInfo("ACN", name="Accenture", security_type="EQUITY", country="Ireland",
                        sector="Technology", market_cap=200_000_000_000)  # fmt: skip
    part = equity.stock_part(info, "ACCENTURE", "TICKER:ACN")
    assert (part.asset_class, part.region, part.market_type) == (
        "Intl Equity",
        "International",
        "Developed",
    )
    assert "provider country" in part.note and part.method == "heuristic"


@pytest.mark.parametrize(
    "cap,bucket",
    [(None, UNKNOWN), (0, UNKNOWN), (1_999_999_999, "Small"), (2_000_000_000, "Mid"),
     (10_000_000_000, "Mid"), (10_000_000_001, "Large")],
)  # fmt: skip
def test_cap_breakpoints(cap, bucket):
    assert equity.cap_bucket(cap) == bucket


def test_unknown_sector_stays_unknown():
    assert sector_name("Information Technology") == UNKNOWN and sector_name(None) == UNKNOWN
    assert sector_name("realestate") == "Real Estate"


# --- money market, private markets, bonds, CDs -------------------------------------------------
@pytest.mark.parametrize(
    "p",
    [
        P("BANK DEPOSIT SWEEP PROGRAM", "QPTRQ"),
        P("ALLSPRING MONEY MRKT FUND PREMIER CLASS", "WMPXX"),
        P("HELD IN MONEY MARKET", "SPAXX", security_type=SecurityType.MMF),
        P("Bank Deposit Sweep", None, security_type=SecurityType.CASH),
    ],
)
def test_money_market_is_cash(clf, p):
    (part,) = check(clf.classify_position(p, ASOF))
    assert part.asset_class == "Cash"


def test_private_markets_fund(clf):
    (part,) = check(clf.classify_position(P("STEPSTONE PRIVATE MARKETS FUND CL S", "XPMSX"), ASOF))
    assert part.asset_class == "Private Equity"


@pytest.mark.parametrize(
    "desc,btype,bucket",
    [
        ("US TREASURY NOTE 0.25% 11/15/2030", "Treasury", "Intermediate"),
        ("UNITED STATES TREAS BILL 03/15/2027", "Treasury", "Short"),
        ("US TREASURY BOND 4.5% 02/15/2045", "Treasury", "Long"),
        ("FNMA 3.5% 06/01/2040 POOL", "Agency MBS", "Long"),
        ("FEDERAL HOME LOAN BKS 2.0% 08/01/2028", UNKNOWN, None),
        ("NEW YORK ST MUNI REV BD 5% 07/01/2033", "Muni", "Intermediate"),
        ("APPLE INC SR NOTE 3.25% 02/23/2033", "Corporate", "Intermediate"),
        ("ALLY BANK CD 4.5% 06/15/2027", "CD", "Short"),
        ("BROKERED CD DISCOVER BANK 12/01/2027", "CD", "Short"),
    ],
)
def test_direct_bonds_and_cds_from_description(clf, desc, btype, bucket):
    if bucket is None:  # agency by name only; just not Unclassified
        c = clf.classify_position(P(desc, security_type=SecurityType.BOND), ASOF)
        assert check(c)[0].asset_class == "US Bonds"
        return
    (part,) = check(clf.classify_position(P(desc, cusip="912828ZT0"), ASOF))
    assert part.asset_class == "US Bonds" and part.bond_type == btype
    assert part.maturity_bucket == bucket and part.region == "US"


def test_cd_maturing_within_a_year_counts_as_cash_when_set():
    clf = Classifier(YFinanceProvider(lambda t: None), config=Config(cd_short_as_cash=True))
    (near,) = check(clf.classify_position(P("ALLY BANK CD 4.5% 06/15/2027"), ASOF))
    (far,) = check(clf.classify_position(P("ALLY BANK CD 4.5% 06/15/2031"), ASOF))
    assert near.asset_class == "Cash" and far.asset_class == "US Bonds"


@pytest.mark.parametrize(
    "text,want",
    [
        ("NOTE 3% 06/15/2030", date(2030, 6, 15)), ("BOND DUE 2035", date(2035, 12, 31)),
        ("CD JAN 2028", date(2028, 1, 1)), ("NOTE 02/30/2030", None), ("NO DATE HERE", None),
        ("NOTE 6/1/30", date(2030, 6, 1)),
    ],
)  # fmt: skip
def test_parse_maturity(text, want):
    assert bonds.parse_maturity(text) == want


def test_maturity_bucket_edges():
    d = date(2026, 11, 29)
    assert bonds.maturity_bucket(date(2029, 11, 28), d) == "Short"
    assert bonds.maturity_bucket(date(2029, 11, 30), d) == "Intermediate"
    assert bonds.maturity_bucket(date(2036, 11, 27), d) == "Intermediate"
    assert bonds.maturity_bucket(date(2037, 12, 31), d) == "Long"
    assert bonds.maturity_bucket(None, d) == UNKNOWN


# --- unclassified and non-ordinary -------------------------------------------------------------
def test_no_symbol_unknown_text_is_unclassified_with_reason(clf):
    c = clf.classify_position(P("INTL VALUE ACCOUNT", None, "62886.03"), ASOF)
    (part,) = check(c)
    assert part.asset_class == "Unclassified" and c.review_reason


def test_symbol_the_provider_does_not_know_is_unclassified(clf):
    c = clf.classify_position(P("MYSTERY CO", "ZZZZQ"), ASOF)
    assert check(c)[0].asset_class == "Unclassified" and "provider" in c.review_reason


def test_non_ordinary_row_goes_to_other_at_reported_value(clf):
    p = Position(description="MARGIN DEBIT", market_value=Decimal("-500"), flag="non_ordinary")
    (part,) = check(clf.classify_position(p, ASOF))
    assert part.asset_class == "Other"


def test_every_sample_symbol_gets_parts_summing_to_one(clf):
    from portfolio_xray.models import Position as Pos

    for sym in RECORDED:
        c = clf.classify_position(Pos(description=sym, symbol=sym, market_value=Decimal(1)), ASOF)
        check(c)
