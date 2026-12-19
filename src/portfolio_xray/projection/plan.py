"""The plan a person enters, its checks, and the file that keeps the last run.

A plan holds a person's ages and amounts: nothing here logs one, and every error is a sentence
with no number from the plan in it. The file stores a birth year, not an age, so it does not go
out of date. The file is a list of entries: at most one without a `name`, the working copy (the
last run), and any number of named plans (a person's saved plans, changed only by saving or
deleting one, never by a run).
"""

from __future__ import annotations

import dataclasses
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..saved_filters import MAX_NAME, clean_name
from .scenarios import STRETCHES

SLIDERS = ("stocks", "bonds", "bills", "inflation")
SLIDER_RANGE = (-20.0, 40.0)  # percent
HEADER = "# Rewritten by the Projection view: comments are not kept.\n"
MAX_PLANS = 50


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
    from_plan: str | None = None  # the named plan this was opened from or saved as
    scenario: dict | None = None  # {key, age}: a stretch of real years, at the first person's age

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
        if self.from_plan is not None:
            d["from_plan"] = self.from_plan
        if self.scenario is not None:
            d["scenario"] = dict(self.scenario)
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
            None if raw.get("from_plan") is None else plan_name(raw["from_plan"]),
            _scenario(raw.get("scenario")),
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):  # .inf, a bad name
        raise PlanError("The plan could not be read.") from None
    validate(plan, this_year)
    return plan


def _scenario(raw: object) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("key"), str):
        raise ValueError("scenario")
    return {"key": raw["key"], "age": int(raw["age"])}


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
    if plan.scenario is not None and plan.scenario["key"] not in STRETCHES:
        raise PlanError("That stress test is not one of the five.")
    if this_year is not None:  # a plan read back from the file is not checked against the clock
        if any(p.birth_year > this_year for p in plan.people):
            raise PlanError("A birth year cannot be in the future.")
        if any(p.retire_year < p.birth_year for p in plan.people):
            raise PlanError("A retirement year cannot be before the birth year.")
        if plan.end_year() < this_year:
            raise PlanError("The plan ends before this year; raise the plan-to age.")
        if any(p.plan_to_age < this_year - p.birth_year for p in plan.people):
            raise PlanError("A plan-to age cannot be below that person's age this year.")
        if plan.scenario is not None:
            first = plan.people[0]
            if not this_year - first.birth_year <= plan.scenario["age"] <= first.plan_to_age:
                raise PlanError(
                    "A stress test must start between your age this year and your plan-to age."
                )


# --- the file --------------------------------------------------------------------------------
class NotFound(PlanError):
    """There is no saved plan of that name."""


NAME_LENGTH = "A plan name cannot be empty or longer than sixty characters."  # 60: MAX_NAME
NAME_CHARS = "A plan name cannot hold a slash or a control character."


def plan_name(name: object) -> str:
    """A saved plan's name, cleaned as a filter's is but with sentences that say "plan" and hold
    no digit and no name."""
    text = name.strip() if isinstance(name, str) else ""
    if not text or len(text) > MAX_NAME:
        raise PlanError(NAME_LENGTH)
    if "/" in text or any(ord(c) < 32 for c in text):
        raise PlanError(NAME_CHARS)
    return text


def clean_plan_name(name: object) -> str:
    """A name for a new saved plan: "Default" in any case is the unsaved plan's own heading and
    cannot be used."""
    text = plan_name(name)
    if text.casefold() == "default":
        raise PlanError("That name cannot be used for a saved plan.")
    return text


@dataclass
class PlanFile:
    """What `projection.yaml` holds: the working copy (None when absent, or when its entry is not
    a valid plan, then `problem` says so), the named plans that are valid, and the raw named
    entries (all of them, in the file's order, so a save keeps one that a hand edit broke)."""

    working: Plan | None = None
    problem: str | None = None
    named: list[tuple[str, Plan]] = field(default_factory=list)
    raw_named: list[dict] = field(default_factory=list)
    raw_working: object = None  # the unnamed entry as read, valid or not
    left_out: int = 0


UNREADABLE = "The projection file could not be read."


def read_file(path: Path) -> PlanFile:
    """The whole file. Raises PlanError (the file is left as it is) when it cannot be read, holds
    more than one entry without a name, or one name twice."""
    path = Path(path)
    out = PlanFile()
    if not path.exists():
        return out
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError, UnicodeError):  # not YAML, not UTF-8, a folder, no access
        raise PlanError(UNREADABLE) from None
    if not data:  # an empty file, or only comments
        return out
    plans = data.get("plans") if isinstance(data, dict) else None
    if plans is None and data != {}:  # something is there, but it is not our list
        raise PlanError(UNREADABLE)
    if plans is None or plans == []:
        return out
    if not isinstance(plans, list):
        raise PlanError(UNREADABLE)
    unnamed, seen = [], set()
    for e in plans:
        if isinstance(e, dict) and e.get("name") is not None:
            try:
                name = plan_name(e["name"])
            except ValueError:
                out.raw_named.append(e)
                out.left_out += 1
                continue
            if name in seen:
                raise PlanError("The projection file holds one plan name twice.")
            seen.add(name)
            out.raw_named.append(e)
            try:
                out.named.append((name, from_dict({**e, "from_plan": None})))
            except PlanError:
                out.left_out += 1
        else:
            unnamed.append(e)
    if len(unnamed) > 1:
        raise PlanError("The projection file holds more than one working plan.")
    if unnamed:
        out.raw_working = unnamed[0]
        try:
            out.working = from_dict(unnamed[0])
        except PlanError:
            out.problem = "The saved plan could not be read; your next run replaces it."
    return out


def load(path: Path) -> Plan | None:
    """The working copy, or None. A file that cannot be read raises PlanError; a working copy that
    is not a valid plan raises InvalidSavedPlan."""
    f = read_file(path)
    if f.problem:
        raise InvalidSavedPlan(f.problem)
    return f.working


def _write(path: Path, entries: list[dict]) -> None:
    """Rewrite the file whole, atomically, owner-only. The caller holds the lock."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:  # mkstemp makes it 0600
            f.write(HEADER + yaml.safe_dump({"plans": entries}, sort_keys=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def stored(name: str, plan: Plan) -> dict:
    """A named plan as the file holds it: its name, then the plan (never `from_plan`)."""
    return {"name": name, **dataclasses.replace(plan, from_plan=None).to_dict()}


def save(path: Path, plan: Plan) -> None:
    """Write the working copy, keeping every named entry as it is. A file that cannot be read is
    refused and left as it is. The caller holds the lock."""
    f = read_file(path)
    _write(path, [plan.to_dict(), *f.raw_named])


def save_named(path: Path, name: str, plan: Plan) -> None:
    """Save `plan` under `name` (replacing a plan of that name in its place) and make it the
    working copy, with `from_plan` the name. The caller holds the lock."""
    name = clean_plan_name(name)
    f = read_file(path)
    entry = stored(name, plan)
    named = list(f.raw_named)
    for i, e in enumerate(named):
        try:
            same = plan_name(e.get("name")) == name
        except ValueError:
            same = False
        if same:
            named[i] = entry
            break
    else:
        if len(named) >= MAX_PLANS:
            raise PlanError("There is a limit on saved plans; delete one first.")
        named.append(entry)
    _write(path, [dataclasses.replace(plan, from_plan=name).to_dict(), *named])


def delete_named(path: Path, name: str) -> None:
    """Remove a named plan; a working copy opened from it loses the link. NotFound when there is
    no such plan. The caller holds the lock."""
    try:
        name = plan_name(name)
    except ValueError:
        raise NotFound("There is no saved plan with that name.") from None
    f = read_file(path)
    kept, found = [], False
    for e in f.raw_named:
        try:
            hit = plan_name(e.get("name")) == name
        except ValueError:
            hit = False
        if hit:
            found = True
        else:
            kept.append(e)
    if not found:
        raise NotFound("There is no saved plan with that name.")
    work = []
    if f.working is not None:
        work = [dataclasses.replace(f.working, from_plan=None).to_dict()
                if f.working.from_plan == name else f.working.to_dict()]  # fmt: skip
    elif f.raw_working is not None:
        work = [f.raw_working]  # an entry that is not a valid plan is kept as it is
    _write(path, [*work, *kept])
