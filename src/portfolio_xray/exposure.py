"""Exposure rows: weights from the classifier become cents that sum to the position's value.

Invariant: for every position with a market value, SUM(exposure.value_cents) equals
market_value_cents, to the cent, including negative values. Checked after every build.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from .classify.common import Classification, Part
from .classify.precedence import Classifier, unclassified
from .db.repo import Repo
from .models import Position


class ReconciliationError(Exception):
    pass


def allocate(total_cents: int, weights: list[float]) -> list[int]:
    """Largest-remainder allocation. The result sums exactly to `total_cents`.

    Works for negative totals (the sign is applied after allocating the magnitude), and for
    weights that do not quite sum to 1 (they are normalized). Exact fractions are used, so
    the answer does not depend on float rounding.
    """
    if not weights:
        raise ValueError("no weights")
    if any(w < 0 for w in weights):
        raise ValueError("weights must be >= 0")
    if total_cents == 0:
        return [0] * len(weights)
    s = sum(weights)
    if s <= 0:
        raise ValueError("weights sum to zero")
    sign = -1 if total_cents < 0 else 1
    mag = abs(total_cents)
    exact = [
        Fraction(w).limit_denominator(10**12) * mag / Fraction(s).limit_denominator(10**12)
        for w in weights
    ]
    floors = [math.floor(x) for x in exact]
    left = mag - sum(floors)
    # biggest fractional part first; ties go to the larger weight, then to the earlier row
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - floors[i]), -weights[i], i))
    for i in order[:left]:
        floors[i] += 1
    return [sign * f for f in floors]


def allocate_signed(total_cents: int, weights: list[float]) -> list[int]:
    """Like `allocate`, but weights may be negative (a fund's netted "Other/Derivatives" row).

    Each weight becomes an exact integer numerator (a fixed 10**12 scale), so floors and
    remainders are plain integer arithmetic: exact, and fast for thousands of rows. Each row gets
    floor(total x numerator / sum); the cents left over go to the largest remainders.
    """
    if not weights:
        raise ValueError("no weights")
    scale = 10**12
    nums = [round(w * scale) for w in weights]
    den = sum(nums)
    if den <= 0:
        raise ValueError("weights sum to zero or less")
    floors, rems = [], []
    for n in nums:
        q, r = divmod(total_cents * n, den)  # floor division: exact for negative numerators
        floors.append(q)
        rems.append(r)
    left = total_cents - sum(floors)
    order = sorted(range(len(nums)), key=lambda i: (-rems[i], i))
    for i in order[:left]:
        floors[i] += 1
    return floors


@dataclass(frozen=True)
class BuildResult:
    rows: int
    unclassified: list[tuple[int, str]]  # (position_id, reason)
    failures: list[int]


def part_row(position: Position, part: Part, cents: int, data_as_of: str | None) -> dict:
    return {
        "source_holding": position.symbol or position.description,
        "security_id": part.security_id,
        "underlying_name": part.underlying_name,
        "asset_class": part.asset_class,
        "region": part.region,
        "market_type": part.market_type,
        "cap": part.cap,
        "style": part.style,
        "sector": part.sector,
        "bond_type": part.bond_type,
        "maturity_bucket": part.maturity_bucket,
        "alt_type": part.alt_type,
        "method": part.method.value,
        "estimate": int(part.estimate),
        "value_cents": cents,
        "data_as_of": part.data_as_of or data_as_of,
        "note": part.note,
    }


def rows_for(position: Position, c: Classification, data_as_of: str | None) -> list[dict]:
    """Rows for one position. Zero-cent rows are dropped unless that would leave none."""
    cents = position.market_value_cents
    if cents is None:
        return []
    weights = [p.weight for p in c.parts]
    split = (
        allocate_signed(cents, weights) if any(w < 0 for w in weights) else allocate(cents, weights)
    )
    rows = [part_row(position, p, v, data_as_of) for p, v in zip(c.parts, split, strict=True)]
    kept = [r for r in rows if r["value_cents"] != 0]
    return kept or rows[:1]


def build_snapshot(
    repo: Repo,
    snapshot_id: int,
    classifier: Classifier,
    statement_date: date,
    on_position=None,
    check=None,
) -> BuildResult:
    """Replace the snapshot's exposure rows. A position that fails to reconcile is rolled
    back to a single Unclassified row at full value, so no value is ever lost."""
    repo.delete_exposures(snapshot_id)
    total_rows, unclassified_list, failures = 0, [], []
    for row in repo.positions_of(snapshot_id):
        if row["market_value_cents"] is None:
            if on_position:
                on_position()
            continue  # held in review; no value to allocate
        position = _position_from_row(row)
        try:
            c = classifier.classify_position(position, statement_date)
            rows = rows_for(position, c, statement_date.isoformat())
            if sum(r["value_cents"] for r in rows) != row["market_value_cents"]:
                raise ReconciliationError("rows do not sum to the position value")
        except Exception as e:  # never drop a holding
            failures.append(row["position_id"])
            c = unclassified(position, f"classification failed: {type(e).__name__}")
            rows = rows_for(position, c, statement_date.isoformat())
        if c.review_reason:
            unclassified_list.append((row["position_id"], c.review_reason))
        for r in rows:
            if r["security_id"]:
                repo.ensure_security_row(r["security_id"], r["underlying_name"])
            repo.insert_exposure(snapshot_id, row["position_id"], r)
            total_rows += 1
        if on_position:
            on_position()
    if check:
        check()  # a stop before the snapshot is reconciled
    repo.commit()
    bad = repo.reconciliation_failures(snapshot_id)
    if bad:
        raise ReconciliationError(f"snapshot {snapshot_id}: {[dict(b) for b in bad]}")
    return BuildResult(total_rows, unclassified_list, failures)


def _position_from_row(row) -> Position:
    from decimal import Decimal

    from .models import SecurityType, from_cents

    stype = None
    if row["security_type"]:
        try:
            stype = SecurityType(row["security_type"])
        except ValueError:
            stype = None
    return Position(
        description=row["description"],
        market_value=from_cents(row["market_value_cents"]),
        symbol=row["symbol"],
        cusip=row["cusip"],
        isin=row["isin"],
        security_type=stype,
        quantity=Decimal(row["quantity"]) if row["quantity"] else None,
        price=Decimal(row["price"]) if row["price"] else None,
        currency=row["currency"],
        flag=row["flag"],
    )
