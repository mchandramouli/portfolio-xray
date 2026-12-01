"""Canonical data model shared by sources, snapshots, classification and exposure."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum


class SecurityType(StrEnum):
    STOCK = "STOCK"
    ETF = "ETF"
    MUTUAL_FUND = "MUTUAL_FUND"
    BOND = "BOND"
    CD = "CD"
    MMF = "MMF"
    CASH = "CASH"
    PRIVATE_EQUITY = "PRIVATE_EQUITY"
    OTHER = "OTHER"


class Method(StrEnum):
    MANUAL = "manual"
    PROXY = "proxy"
    LOOKTHROUGH = "lookthrough"
    FUND_LEVEL = "fund_level"
    REFERENCE = "reference"
    HEURISTIC = "heuristic"
    UNCLASSIFIED = "unclassified"


class AssetClass(StrEnum):
    US_EQUITY = "US Equity"
    INTL_EQUITY = "Intl Equity"
    US_BONDS = "US Bonds"
    INTL_BONDS = "Intl Bonds"
    CASH = "Cash"
    ALTERNATIVES = "Alternatives"
    PRIVATE_EQUITY = "Private Equity"
    OTHER = "Other"
    UNCLASSIFIED = "Unclassified"


class SnapshotStatus(StrEnum):
    BUILDING = "building"
    ACTIVE = "active"
    HELD = "held"
    INCOMPLETE = "incomplete"


class DateSource(StrEnum):
    FILE = "file"
    MTIME = "mtime"
    OVERRIDE = "override"


UNKNOWN = "Unknown"


def to_cents(amount: Decimal) -> int:
    """Whole cents, rounded half up. Money is never a float."""
    if not isinstance(amount, Decimal):
        raise TypeError(f"money must be Decimal, got {type(amount).__name__}")
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> Decimal:
    return Decimal(cents) / 100


def _check_decimal(name: str, value: object, optional: bool = True) -> None:
    if value is None and optional:
        return
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be Decimal, got {type(value).__name__}")


@dataclass(frozen=True)
class Position:
    """One holding in one account, as stated by the source.

    Account identity lives on `Statement`, not here: a plugin never sees the salt.
    `market_value` is None only for a row with no usable value (held in review).
    """

    description: str
    market_value: Decimal | None
    symbol: str | None = None
    cusip: str | None = None
    isin: str | None = None
    security_type: SecurityType | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    currency: str = "USD"
    cost_basis: Decimal | None = None
    raw: dict[str, str] = field(default_factory=dict, repr=False)  # account number masked
    flag: str | None = None  # set by review.py, never by a plugin

    def __post_init__(self) -> None:
        if not self.description or not self.description.strip():
            raise ValueError("description is required")
        for name in ("market_value", "quantity", "price", "cost_basis"):
            _check_decimal(name, getattr(self, name))
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError(f"bad currency {self.currency!r}")
        object.__setattr__(self, "currency", self.currency.upper())
        if self.security_type is not None and not isinstance(self.security_type, SecurityType):
            object.__setattr__(self, "security_type", SecurityType(self.security_type))

    @property
    def market_value_cents(self) -> int | None:
        return None if self.market_value is None else to_cents(self.market_value)

    @property
    def name(self) -> str:
        return self.symbol or self.description


@dataclass(frozen=True)
class Statement:
    """A full statement of one account, as parsed from a file."""

    institution: str
    source_id: str
    account_id: str | None = field(repr=False)  # raw id; hashed in accounts.py, never stored
    label_hint: str | None  # e.g. plan name or nickname
    account_type_hint: str | None
    statement_date: date | None
    date_source: str  # "file" (content or filename) | "none" when the source gave no date
    positions: tuple[Position, ...]
    cash_included: bool = True
    stated_total: Decimal | None = None  # a total the file states for itself
    notes: tuple[str, ...] = ()
    incomplete_reasons: tuple[str, ...] = ()  # e.g. a total stated in the file did not reconcile

    def __post_init__(self) -> None:
        if not isinstance(self.positions, tuple):
            object.__setattr__(self, "positions", tuple(self.positions))

    @property
    def total(self) -> Decimal:
        return sum(
            (p.market_value for p in self.positions if p.market_value is not None), Decimal(0)
        )


@dataclass(frozen=True)
class SecurityInfo:
    ticker: str
    name: str | None = None
    security_type: str | None = None  # provider quoteType: EQUITY, ETF, MUTUALFUND ...
    sector: str | None = None
    country: str | None = None
    market_cap: int | None = None


@dataclass(frozen=True)
class FundInfo:
    ticker: str
    name: str | None = None
    category: str | None = None
    asset_classes: dict[str, float] = field(default_factory=dict)  # fractions, not money
    sector_weightings: dict[str, float] = field(default_factory=dict)
    top_holdings: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class ExposureRow:
    source_holding: str
    underlying_name: str
    asset_class: str
    method: Method
    value_cents: int
    security_id: str | None = None
    region: str = UNKNOWN
    market_type: str = UNKNOWN
    cap: str = UNKNOWN
    style: str = UNKNOWN
    sector: str = UNKNOWN
    bond_type: str = UNKNOWN
    maturity_bucket: str = UNKNOWN
    alt_type: str | None = None
    data_as_of: str | None = None


def last_four(account_id: str | None) -> str:
    """The only part of an account number that is ever shown or stored in clear."""
    if not account_id:
        return ""
    s = "".join(ch for ch in str(account_id) if ch.isalnum())
    return s[-4:]
