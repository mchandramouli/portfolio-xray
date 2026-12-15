"""Task 4.2: which series each asset class draws from."""

import pytest

from portfolio_xray.models import AssetClass
from portfolio_xray.projection.mix import SERIES_OF, UNMAPPED, MixError, from_totals


def test_every_asset_class_the_engine_can_write_is_mapped():
    for ac in AssetClass:
        assert ac.value in SERIES_OF or ac.value in UNMAPPED, ac


def test_the_table():
    assert SERIES_OF == {
        "US Equity": "stocks", "Intl Equity": "stocks", "Private Equity": "stocks",
        "US Bonds": "bonds", "Intl Bonds": "bonds", "Cash": "bills",
    }  # fmt: skip
    assert UNMAPPED == {"Alternatives", "Other", "Unclassified"}


def test_weights_are_the_three_series_over_their_sum_and_the_rest_is_reported():
    m = from_totals({
        "US Equity": 300_00, "Intl Equity": 100_00, "Private Equity": 100_00,
        "US Bonds": 200_00, "Intl Bonds": 100_00, "Cash": 200_00,
        "Alternatives": 10_00, "Other": 20_00, "Unclassified": 30_00,
    })  # fmt: skip
    assert (m.stocks, m.bonds, m.bills) == pytest.approx((0.5, 0.3, 0.2))
    assert m.unmapped_cents == 60_00 and m.total_cents == 1060_00


def test_a_class_nobody_mapped_is_reported_not_dropped():
    m = from_totals({"US Equity": 100_00, "Something New": 50_00})
    assert m.unmapped_cents == 50_00 and m.total_cents == 150_00


def test_no_dollars_in_the_three_series_is_refused_with_a_sentence():
    with pytest.raises(MixError) as e:
        from_totals({"Other": 100_00})
    assert str(e.value).endswith(".") and not any(c.isdigit() for c in str(e.value))
    with pytest.raises(MixError):
        from_totals({})
