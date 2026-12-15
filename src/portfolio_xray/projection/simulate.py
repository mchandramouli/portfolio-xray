"""The Monte Carlo itself: a pure function. No database, file or clock; "this year" is an
argument. Floats and numpy here only (the one written exception to the cents rule).

The rules of one path are in docs/tasks.md (task 4.2) and docs/design.md.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .history import History
from .mix import Mix
from .plan import Plan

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


def shifted(table: History, sliders: dict[str, float]) -> dict[str, np.ndarray]:
    """Each series by year; a slider shifts every year by (value minus the series' average)."""
    avg = table.averages
    out = {}
    for name in ("stocks", "bonds", "bills", "inflation"):
        series = np.array(getattr(table, name), dtype=float)
        if name in sliders:
            series = series + (sliders[name] / 100.0 - avg[name])
        out[name] = series
    return out


def draws(
    table: History, plan: Plan, paths: int, years: int, seed: int = SEED
) -> dict[str, np.ndarray]:
    """The drawn values, shape (paths, years), for each of the four series."""
    idx = np.random.default_rng(seed).integers(0, len(table.years), size=(paths, years))
    return {k: v[idx] for k, v in shifted(table, plan.sliders).items()}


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
            flow = -np.maximum(0.0, withdrawal - ss)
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
    )


def to_cents(a: np.ndarray) -> list[int]:
    return [int(x) for x in np.rint(a * 100.0)]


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
    return {
        "success_rate": result.success_rate,
        "paths": result.paths,
        "years": result.years,
        "ages": result.ages,
        "nominal": {k: to_cents(v) for k, v in result.nominal.items()},
        "today": {k: to_cents(v) for k, v in result.today.items()},
    }
