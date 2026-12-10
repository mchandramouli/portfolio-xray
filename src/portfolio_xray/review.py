"""Row screening and the review queue.

Rules (design, "What happens when something can't be processed"):
* no usable market value  -> kept, flagged, snapshot incomplete
* not an ordinary long holding (pending activity, margin debt, short, option)
                           -> never dropped; kept at its reported value (may be negative) as "Other"
* not USD                  -> not converted, not added to totals, snapshot incomplete
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal

from .db.repo import Repo
from .models import Position, Statement

NO_VALUE, NON_ORDINARY, NON_USD = "no_value", "non_ordinary", "non_usd"

_NON_ORDINARY_TEXT = re.compile(
    r"\b(PENDING|MARGIN\s+(DEBIT|BALANCE|LOAN|INTEREST)|DEBIT\s+BALANCE|SHORT\s+(POSITION|SALE)|"
    r"UNSETTLED|OPTION)\b",
    re.I,
)
_DATE_IN_TEXT = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}")
_CALL_PUT = re.compile(r"\b(CALL|PUT)\b")
_OCC_SYMBOL = re.compile(r"\b[A-Z]{1,6}\s?\d{6}[CP]\d{5,8}\b")  # e.g. AAPL 261218C00250000
_OPTION_SECTIONS = {"options"}


def _is_option(text: str) -> bool:
    upper = text.upper()
    dated_call_put = _CALL_PUT.search(upper) and _DATE_IN_TEXT.search(upper)
    return bool(dated_call_put or _OCC_SYMBOL.search(upper))


def non_ordinary_reason(p: Position) -> str | None:
    if p.market_value is not None and p.market_value < 0:
        return "negative value (short, margin debt or pending debit)"
    if p.quantity is not None and p.quantity < 0:
        return "negative quantity (short position)"
    if _NON_ORDINARY_TEXT.search(p.description) or _is_option(p.description):
        return "description looks like an option, margin or pending item"
    if p.raw.get("section", "").strip().lower() in _OPTION_SECTIONS:
        return "listed in an options section"
    return None


@dataclass(frozen=True)
class Screened:
    positions: tuple[Position, ...]
    incomplete: bool
    reasons: tuple[str, ...]


def screen(st: Statement) -> Screened:
    """Flag each row. Never drops one: the output has the same rows as the input."""
    out: list[Position] = []
    reasons = list(st.incomplete_reasons)
    for p in st.positions:
        if p.market_value is None:
            out.append(replace(p, flag=NO_VALUE))
            reasons.append(f"no market value: {p.name}")
        elif p.currency != "USD":
            # Not converted and not added to totals. The foreign amount stays in the raw row.
            raw = {**p.raw, "foreign_market_value": str(p.market_value), "currency": p.currency}
            out.append(replace(p, flag=NON_USD, market_value=None, raw=raw))
            reasons.append(f"non-USD ({p.currency}): {p.name}")
        elif non_ordinary_reason(p):
            out.append(replace(p, flag=NON_ORDINARY))
        else:
            out.append(p)
    return Screened(tuple(out), bool(reasons), tuple(reasons))


def queue_rows(
    repo: Repo, snapshot_id: int, position_ids: tuple[int, ...], positions: tuple[Position, ...]
) -> int:
    """Add a review item for each flagged row, once. Returns the number of open items added."""
    kinds = {NO_VALUE: "row_no_value", NON_ORDINARY: "non_ordinary_row", NON_USD: "non_usd"}
    n = 0
    for pid, p in zip(position_ids, positions, strict=True):
        if p.flag:
            ref = {"snapshot": snapshot_id, "position": pid, "name": p.name}
            before = len(repo.list_review_items("open", kinds[p.flag]))
            repo.add_review_item(kinds[p.flag], ref)
            n += len(repo.list_review_items("open", kinds[p.flag])) - before
    return n


def describe(item) -> str:
    ref = json.loads(item["ref"])
    bits = ", ".join(f"{k}={v}" for k, v in ref.items())
    return f"#{item['item_id']} {item['kind']} [{item['status']}] {bits}"


def total_usd(positions: tuple[Position, ...]) -> Decimal:
    return sum((p.market_value for p in positions if p.market_value is not None), Decimal(0))
