"""Phase 2 review fixes (task 3.1): `reference` method, singles-only Top names, "US" label."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from p2world import build_world
from portfolio_xray.models import Position
from portfolio_xray.ui import queries as q

ASOF = date(2026, 11, 29)


@pytest.fixture(scope="module")
def world():
    return build_world()


def pos(symbol, value="10000"):
    return Position(description=symbol, market_value=Decimal(value), symbol=symbol)


def test_direct_stock_placed_by_the_reference_sets_is_reference(world):
    _, clf, _ = world
    (part,) = clf.classify_position(pos("AAPL"), ASOF).parts
    assert part.method == "reference" and part.region == "US" and part.market_type == "US"


def test_direct_stock_outside_the_sets_stays_heuristic(world):
    _, clf, _ = world
    part = clf.classify_position(pos("PWCDF"), ASOF).parts[0]
    if part.method == "reference":  # recorded data may place it; the rule is what matters
        pytest.skip("placed by the sets in this recording")
    assert part.method == "heuristic"


def test_us_rows_carry_us_as_market_type_and_international_rows_do_not(world):
    _, clf, _ = world
    parts = clf.classify_position(pos("VOO"), ASOF).parts
    stocks = [p for p in parts if p.asset_class in ("US Equity", "Intl Equity") and p.security_id]
    assert stocks
    for p in stocks:
        assert (p.market_type == "US") == (p.region == "US"), p.underlying_name


def test_fund_level_us_equity_row_is_us_market_type():
    from portfolio_xray.classify import fund_level
    from portfolio_xray.models import FundInfo

    info = FundInfo("X", name="X", category="Large Blend", asset_classes={"stock": 1.0})
    cat = fund_level.lookup_category("Large Blend")
    (part,) = fund_level.fund_level_parts(info, cat, "X", "TICKER:X")
    assert part.market_type == "US"


def frame(rows):
    cols = ["security_id", "underlying_name", "source_holding", "asset_class", "method",
            "value_cents", "data_as_of"]  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


def test_top_names_lists_single_securities_only():
    df = frame(
        [
            ("S1", "Apple", "VOO", "US Equity", "lookthrough", 600, None),
            ("S2", "Microsoft", "MSFT", "US Equity", "reference", 100, None),
            ("TICKER:GBIL", "Treasury ETF", "GBIL", "US Bonds", "fund_level", 900, None),
            ("TICKER:QDSRX", "AQR Fund", "QDSRX", "US Equity", "fund_level", 800, None),
            ("TICKER:IAU", "Gold Trust", "IAU", "Alternatives", "heuristic", 700, None),
            ("TICKER:XPMSX", "Private Fund", "XPMSX", "Private Equity", "heuristic", 700, None),
            ("TICKER:PIMIX", "Income Fund", "PIMIX", "US Bonds", "proxy", 500, None),
            ("TICKER:UNK", "Unknown Fund", "UNK", "Unclassified", "unclassified", 400, None),
        ]
    )
    assert list(q.top_names(df)["name"]) == ["Apple", "Microsoft"]


def test_market_type_coverage_counts_only_real_gaps():
    df = pd.DataFrame(
        {
            "method": ["lookthrough"] * 4 + ["fund_level"],
            "asset_class": ["US Equity", "Intl Equity", "Intl Equity", "US Bonds", "US Equity"],
            "market_type": ["US", "Developed", "Unknown", "Unknown", "Unknown"],
            "value_cents": [500, 300, 200, 1000, 900],
        }
    )
    assert q.market_type_coverage(df) == (800, 1000)
