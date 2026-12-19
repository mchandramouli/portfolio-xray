"""The Monte Carlo itself: a pure function. No database, file or clock; "this year" is an
argument. Floats and numpy here only (the one written exception to the cents rule).

The rules of one path are in docs/tasks.md (task 4.2) and docs/design.md.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .history import History
from .mix import Mix
from .plan import Plan
from .scenarios import SERIES, STRETCHES

SEED = 20261215  # one constant: the same inputs always give the same answer
QUANTILES = {"p10": 10, "p50": 50, "p90": 90}


@dataclass
class Result:
    success_rate: float
    paths: int
    years: list[int]
    ages: list[list[int]]  # one list per person
    nominal: dict[str, np.ndarray]  # dollars, by year
    today: dict[str, np.ndarray]
    withdrawn: dict[str, np.ndarray]  # nominal / today: the planned amount, NaN before retirement
    scenario: dict | None = None  # the stretch, the years it covers, and the rate without it


class ShiftError(ValueError):
    """No shift gives the series that return; the message is a sentence with no amounts."""


def compounded(x: np.ndarray) -> float:
    """The yearly return that gives the same growth over the years of `x`, as a fraction."""
    return float(np.expm1(np.mean(np.log1p(x))))


def solve_shift(x: np.ndarray, target: float) -> float:
    """The one amount that, added to every year of `x`, makes it compound to `target` (a
    fraction). Bisection on the amount, between the lowest that keeps every year above -100%
    and a high one; the compounded return only rises with the amount."""
    refuse = ShiftError("That return cannot be reached from the history; choose another.")
    if not np.isfinite(target) or target <= -1.0:
        raise refuse
    lo = -1.0 - float(x.min())  # at or below this some year is -100% or worse
    hi = max(1.0, target + 1.0) + 1.0
    if compounded(x + hi) < target:
        raise refuse
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if mid <= lo or mid >= hi:
            break
        if mid + float(x.min()) <= -1.0 or compounded(x + mid) < target:
            lo = mid
        else:
            hi = mid
    amount = (lo + hi) / 2.0
    if amount + float(x.min()) <= -1.0 or abs(compounded(x + amount) - target) > 1e-9:
        raise refuse
    return amount


def shifted(table: History, sliders: dict[str, float]) -> dict[str, np.ndarray]:
    """Each series by year. A slider is the series' compounded yearly return: the series is
    moved, every year by the one amount, until it compounds to that value. A series with no
    slider is the history."""
    out = {}
    for name in ("stocks", "bonds", "bills", "inflation"):
        series = np.array(getattr(table, name), dtype=float)
        if name in sliders:
            series = series + solve_shift(series, sliders[name] / 100.0)
        out[name] = series
    return out


def mix_return(table: History, mix: Mix, sliders: dict[str, float]) -> dict[str, float]:
    """The mix's compounded return, in percent: the mix-weighted yearly returns of the series as
    shifted (the mix is rebalanced every year), the same with no slider, and the first after the
    compounded inflation as shifted."""

    def of(s: dict[str, np.ndarray]) -> float:
        return compounded(
            mix.stocks * s["stocks"] + mix.bonds * s["bonds"] + mix.bills * s["bills"]
        )

    s = shifted(table, sliders)
    now, then = of(s), of(shifted(table, {}))
    after = (1.0 + now) / (1.0 + compounded(s["inflation"])) - 1.0
    return {"compounded": now * 100.0, "history": then * 100.0, "after_inflation": after * 100.0}


def draws(
    table: History, plan: Plan, paths: int, years: int, seed: int = SEED
) -> dict[str, np.ndarray]:
    """The drawn values, shape (paths, years), for each of the four series."""
    idx = np.random.default_rng(seed).integers(0, len(table.years), size=(paths, years))
    return {k: v[idx] for k, v in shifted(table, plan.sliders).items()}


def apply_stretch(
    table: History, plan: Plan, d: dict[str, np.ndarray], years: list[int]
) -> tuple[int, int] | None:
    """Overwrite, in every path, the plan's years the stretch covers with that calendar year's
    values from the table as they happened: not drawn, and not shifted by the assumptions. The
    years it would cover after the plan's end are cut off. Returns the first and last plan year it
    covers, or None with no stretch (or none inside the plan)."""
    if plan.scenario is None:
        return None
    _, first, last = STRETCHES[plan.scenario["key"]]
    start = plan.people[0].birth_year + plan.scenario["age"]
    covered = [t for t, year in enumerate(years) if start <= year <= start + (last - first)]
    for t in covered:
        row = table.years.index(first + years[t] - start)
        for k in SERIES:
            d[k][:, t] = getattr(table, k)[row]
    return (years[covered[0]], years[covered[-1]]) if covered else None


def scenario_info(table: History, plan: Plan, span: tuple[int, int], without: float) -> dict:
    label, first, last = STRETCHES[plan.scenario["key"]]
    return {
        "key": plan.scenario["key"], "label": label, "age": plan.scenario["age"],
        "first_year": first, "last_year": last, "start_year": span[0], "end_year": span[1],
        "without_success_rate": without,
    }  # fmt: skip


def simulate(
    table: History,
    plan: Plan,
    start: float,
    mix: Mix,
    paths: int = 10_000,
    seed: int = SEED,
    *,
    this_year: int,
) -> Result:
    """`start` in dollars; the plan's amounts are cents and are converted here."""
    years = list(range(this_year, plan.end_year() + 1))
    n = len(years)
    d = draws(table, plan, paths, n, seed)
    span = apply_stretch(table, plan, d, years)
    ret = mix.stocks * d["stocks"] + mix.bonds * d["bonds"] + mix.bills * d["bills"]
    retire = max(min(p.retire_year for p in plan.people), this_year)
    savings = plan.savings_cents / 100.0
    fixed = None if plan.withdrawal_cents is None else plan.withdrawal_cents / 100.0
    share = None if plan.withdrawal_percent is None else plan.withdrawal_percent / 100.0

    balance = np.full(paths, float(start))
    level = np.ones(paths)
    alive = np.ones(paths, dtype=bool)
    base = level_then = None
    nominal = np.empty((paths, n))
    today = np.empty((paths, n))
    wanted_nominal = np.full((paths, n), np.nan)  # the planned withdrawal after Social Security
    wanted_today = np.full((paths, n), np.nan)  # at the prices of the year it is taken
    for t, year in enumerate(years):
        if year < retire:
            flow = savings * level
        else:
            if fixed is not None:
                withdrawal = fixed * level
            else:
                if base is None:  # the balance at the start of the retirement year
                    base, level_then = share * balance, level.copy()
                withdrawal = base * (level / level_then)
            ss = 0.0
            for p in plan.people:
                if p.ss_start_age <= year - p.birth_year <= p.plan_to_age:
                    ss = ss + (p.ss_cents / 100.0) * level
            wanted = np.maximum(0.0, withdrawal - ss)  # for every path, failed or not
            wanted_nominal[:, t], wanted_today[:, t] = wanted, wanted / level
            flow = -wanted
        balance = (balance + flow) * (1.0 + ret[:, t])
        alive &= balance > 0
        balance = np.where(alive, balance, 0.0)
        level = level * (1.0 + d["inflation"][:, t])
        nominal[:, t] = balance
        today[:, t] = balance / level
    q = list(QUANTILES.values())
    return Result(
        float(alive.mean()),
        paths,
        years,
        [[y - p.birth_year for y in years] for p in plan.people],
        dict(zip(QUANTILES, np.percentile(nominal, q, axis=0), strict=True)),
        dict(zip(QUANTILES, np.percentile(today, q, axis=0), strict=True)),
        {
            "nominal": median_from(wanted_nominal, retire - this_year),
            "today": median_from(wanted_today, retire - this_year),
        },
        None if span is None else scenario_info(
            table, plan, span,
            simulate(table, replace(plan, scenario=None), start, mix, paths, seed,
                     this_year=this_year).success_rate,
        ),
    )  # fmt: skip


def median_from(a: np.ndarray, first: int) -> np.ndarray:
    """The median over the paths of each year from column `first` on; NaN before it."""
    out = np.full(a.shape[1], np.nan)
    if first < a.shape[1]:
        out[first:] = np.median(a[:, first:], axis=0)
    return out


def to_cents(a: np.ndarray) -> list[int]:
    return [int(x) for x in np.rint(a * 100.0)]


def to_cents_or_none(a: np.ndarray) -> list[int | None]:
    """Integer cents, and None for a year with no amount (NaN)."""
    return [None if np.isnan(x) else int(np.rint(x * 100.0)) for x in a]


def averages(table: History) -> dict[str, dict[str, float]]:
    """Each series' simple and compounded average, in percent."""
    out = {}
    for name, simple in table.averages.items():
        grown = float(np.prod(1.0 + np.array(getattr(table, name))))
        out[name] = {
            "simple": simple * 100.0,
            "compounded": (grown ** (1.0 / len(table.years)) - 1.0) * 100.0,
        }
    return out


def report(result: Result) -> dict:
    """The API's answer: balances in integer cents."""
    out = {
        "success_rate": result.success_rate,
        "paths": result.paths,
        "years": result.years,
        "ages": result.ages,
        "nominal": {k: to_cents(v) for k, v in result.nominal.items()},
        "today": {k: to_cents(v) for k, v in result.today.items()},
        "withdrawn": {k: to_cents_or_none(v) for k, v in result.withdrawn.items()},
    }
    if result.scenario is not None:  # without a stretch the answer is as it always was
        out["scenario"] = result.scenario
    return out
