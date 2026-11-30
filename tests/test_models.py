from decimal import Decimal

import pytest

from portfolio_xray.models import Position, SecurityType, from_cents, to_cents


def test_position_minimal():
    p = Position(description="X", market_value=Decimal("1.50"))
    assert p.currency == "USD" and p.market_value_cents == 150 and p.name == "X"


def test_position_normalizes_currency_and_type():
    p = Position(description="X", market_value=Decimal(1), currency="usd", security_type="ETF")
    assert p.currency == "USD" and p.security_type is SecurityType.ETF


def test_position_rejects_float_money():
    with pytest.raises(TypeError):
        Position(description="X", market_value=1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Position(description="X", market_value=Decimal(1), quantity=2.0)  # type: ignore[arg-type]


def test_position_rejects_blank_description_and_bad_currency():
    with pytest.raises(ValueError):
        Position(description=" ", market_value=Decimal(1))
    with pytest.raises(ValueError):
        Position(description="X", market_value=Decimal(1), currency="US")


def test_position_no_value_allowed():
    assert Position(description="X", market_value=None).market_value_cents is None


@pytest.mark.parametrize(
    "amount,cents",
    [("0.005", 1), ("-0.005", -1), ("1234.567", 123457), ("-26.70", -2670), ("0", 0)],
)
def test_to_cents_half_up_away_from_zero(amount, cents):
    assert to_cents(Decimal(amount)) == cents


def test_to_cents_rejects_float():
    with pytest.raises(TypeError):
        to_cents(1.0)  # type: ignore[arg-type]


def test_from_cents_roundtrip():
    assert from_cents(-2670) == Decimal("-26.70")
