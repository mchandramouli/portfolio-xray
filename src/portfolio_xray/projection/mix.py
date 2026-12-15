"""Which historical series each asset class draws from, and the portfolio's mix of them."""

from __future__ import annotations

from dataclasses import dataclass

SERIES_OF = {
    "US Equity": "stocks",
    "Intl Equity": "stocks",
    "Private Equity": "stocks",
    "US Bonds": "bonds",
    "Intl Bonds": "bonds",
    "Cash": "bills",
}
UNMAPPED = frozenset({"Alternatives", "Other", "Unclassified"})


class MixError(ValueError):
    """The mix cannot be made; the message is a sentence with no amounts."""


@dataclass(frozen=True)
class Mix:
    stocks: float
    bonds: float
    bills: float
    unmapped_cents: int = 0
    total_cents: int = 0

    def weights(self) -> dict[str, float]:
        return {"stocks": self.stocks, "bonds": self.bonds, "bills": self.bills}


def from_totals(cents_by_class: dict[str, int]) -> Mix:
    """Weights are the three series' dollars over their sum. Alternatives, Other, Unclassified
    and any class not in the table are counted in `unmapped_cents`; they take the mix of the
    rest, and are part of the total."""
    dollars = {"stocks": 0, "bonds": 0, "bills": 0}
    unmapped = 0
    for cls, cents in cents_by_class.items():
        series = SERIES_OF.get(cls)
        if series:
            dollars[series] += cents
        else:
            unmapped += cents
    mapped = sum(dollars.values())
    if mapped <= 0:
        raise MixError("There are no stocks, bonds or cash in your open accounts to project from.")
    return Mix(
        dollars["stocks"] / mapped,
        dollars["bonds"] / mapped,
        dollars["bills"] / mapped,
        unmapped,
        mapped + unmapped,
    )
