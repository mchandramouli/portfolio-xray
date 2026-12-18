"""The plan a person enters, its checks, and the file that keeps the last run.

A plan holds a person's ages and amounts: nothing here logs one, and every error is a sentence
with no number from the plan in it. The file stores a birth year, not an age, so it does not go
out of date. It is a list of plans (one entry today, the last run).
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..saved_filters import clean_name

SLIDERS = ("stocks", "bonds", "bills", "inflation")
SLIDER_RANGE = (-20.0, 40.0)  # percent
HEADER = "# Rewritten by the Projection view: comments are not kept.\n"


class PlanError(ValueError):
    """The plan or its file is not usable; the message is a sentence fit to show."""


class InvalidSavedPlan(PlanError):
    """The file has exactly one entry and it fails the plan's checks (a hand edit, a field from
    another version). Unlike an unreadable file, the next run may replace it."""


@dataclass(frozen=True)
class Person:
    birth_year: int
    retire_year: int
    plan_to_age: int
    ss_cents: int  # a year, in today's dollars
    ss_start_age: int


@dataclass(frozen=True)
class Plan:
    people: tuple[Person, ...]
    savings_cents: int  # a year, in today's dollars, until the first retirement year
    withdrawal_cents: int | None  # a year in today's dollars, or
    withdrawal_percent: float | None  # a share of the balance in the retirement year
    sliders: dict[str, float] = field(default_factory=dict)  # percent; absent means history
    filter: str | None = None  # a saved filter's name; none means every open account

    def end_year(self) -> int:
        return max(p.birth_year + p.plan_to_age for p in self.people)

    def to_dict(self) -> dict:
        d = {
            "people": [vars(p).copy() for p in self.people],
            "savings_cents": self.savings_cents,
            "withdrawal_cents": self.withdrawal_cents,
            "withdrawal_percent": self.withdrawal_percent,
            "sliders": dict(self.sliders),
        }
        if self.filter is not None:  # a plan without one is written as it always was
            d["filter"] = self.filter
        return d


def from_dict(raw: object, this_year: int | None = None) -> Plan:
    """Build and check a plan. With `this_year`, also refuse a plan that has already ended."""
    if not isinstance(raw, dict) or not isinstance(raw.get("people"), list):
        raise PlanError("The plan could not be read.")
    try:
        people = tuple(
            Person(
                int(p["birth_year"]),
                int(p["retire_year"]),
                int(p.get("plan_to_age", 95)),
                int(p.get("ss_cents", 0)),
                int(p.get("ss_start_age", 67)),
            )  # fmt: skip
            for p in raw["people"]
        )
        w_cents = raw.get("withdrawal_cents")
        w_pct = raw.get("withdrawal_percent")
        plan = Plan(
            people,
            int(raw.get("savings_cents") or 0),
            None if w_cents is None else int(w_cents),
            None if w_pct is None else float(w_pct),
            {str(k): float(v) for k, v in (raw.get("sliders") or {}).items()},
            None if raw.get("filter") is None else clean_name(raw["filter"]),
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):  # .inf, a bad name
        raise PlanError("The plan could not be read.") from None
    validate(plan, this_year)
    return plan


def validate(plan: Plan, this_year: int | None = None) -> None:
    if not 1 <= len(plan.people) <= 2:
        raise PlanError("A plan is for one person or two.")
    for p in plan.people:
        if not 62 <= p.ss_start_age <= 70:
            raise PlanError("Social Security can start between age 62 and 70 only.")
        if min(p.ss_cents, plan.savings_cents) < 0:
            raise PlanError("Amounts cannot be negative.")
    if (plan.withdrawal_cents is None) == (plan.withdrawal_percent is None):
        raise PlanError("Give the withdrawal as dollars a year or as a percent, not both.")
    if (plan.withdrawal_cents or 0) < 0 or not 0 <= (plan.withdrawal_percent or 0) <= 100:
        raise PlanError("The withdrawal is out of range.")
    for k, v in plan.sliders.items():
        if k not in SLIDERS:
            raise PlanError("That slider is not one of the four.")
        if not SLIDER_RANGE[0] <= v <= SLIDER_RANGE[1]:
            raise PlanError("A slider value is out of range.")
    if this_year is not None:  # a plan read back from the file is not checked against the clock
        if any(p.birth_year > this_year for p in plan.people):
            raise PlanError("A birth year cannot be in the future.")
        if any(p.retire_year < p.birth_year for p in plan.people):
            raise PlanError("A retirement year cannot be before the birth year.")
        if plan.end_year() < this_year:
            raise PlanError("The plan ends before this year; raise the plan-to age.")
        if any(p.plan_to_age < this_year - p.birth_year for p in plan.people):
            raise PlanError("A plan-to age cannot be below that person's age this year.")


# --- the file --------------------------------------------------------------------------------
def load(path: Path) -> Plan | None:
    """The saved plan, or None. A file that cannot be read, or holds more than one entry, raises
    PlanError; one entry that is not a valid plan raises InvalidSavedPlan."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError, UnicodeError):  # not YAML, not UTF-8, a folder, no access
        raise PlanError("The projection file could not be read.") from None
    if not data:  # an empty file, or only comments
        return None
    plans = data.get("plans") if isinstance(data, dict) else None
    if plans is None and data != {}:  # something is there, but it is not our list
        raise PlanError("The projection file could not be read.")
    if plans is None or plans == []:
        return None
    if not isinstance(plans, list):
        raise PlanError("The projection file could not be read.")
    if len(plans) > 1:
        raise PlanError("The projection file holds more than one plan; this version reads one.")
    try:
        return from_dict(plans[0])
    except PlanError:
        raise InvalidSavedPlan(
            "The saved plan could not be read; your next run replaces it."
        ) from None


def save(path: Path, plan: Plan) -> None:
    """Rewrite the file whole, atomically, owner-only. The caller holds the lock."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:  # mkstemp makes it 0600
            f.write(HEADER + yaml.safe_dump({"plans": [plan.to_dict()]}, sort_keys=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
