"""Task 4.3f (a): the planned withdrawal after Social Security, by year, in the engine's answer."""

import numpy as np
import pytest

from portfolio_xray.projection.history import load
from portfolio_xray.projection.mix import Mix
from portfolio_xray.projection.plan import Person, Plan
from portfolio_xray.projection.simulate import draws, report, simulate

TABLE = load()
NOW = 2030
MIX = Mix(0.6, 0.3, 0.1)
PATHS = 2000


def person(birth=1965, retire=2035, plan_to=90, ss=0, ss_age=67):
    return Person(birth, retire, plan_to, ss * 100, ss_age)


def plan(*people, w=None, pct=None, savings=0, sliders=None):
    return Plan(
        tuple(people), savings * 100, None if w is None else w * 100, pct, dict(sliders or {})
    )


def answer(p, start=1_500_000.0):
    res = simulate(TABLE, p, start, MIX, paths=PATHS, this_year=NOW)
    return res, report(res)


def years_of(p):
    return list(range(NOW, p.end_year() + 1))


def levels(p):
    """Each path's price level before each year's inflation, from the test's own cumulative
    product of the drawn inflation."""
    infl = draws(TABLE, p, PATHS, len(years_of(p)))["inflation"]
    return np.cumprod(np.hstack([np.ones((PATHS, 1)), 1.0 + infl[:, :-1]]), axis=1)


def ss_in(p, year):
    return sum(
        q.ss_cents / 100 for q in p.people if q.ss_start_age <= year - q.birth_year <= q.plan_to_age
    )


def cents(x):
    return int(np.rint(x * 100.0))


def test_dollars_one_person_no_social_security_is_the_withdrawal_every_year_to_the_cent():
    p = plan(person(), w=80_000)
    _, r = answer(p)
    ys = years_of(p)
    assert len(r["withdrawn"]["today"]) == len(r["withdrawn"]["nominal"]) == len(ys)
    for y, v in zip(ys, r["withdrawn"]["today"], strict=True):
        assert v == (None if y < 2035 else 8_000_000), y


def test_with_social_security_from_67_the_withdrawal_steps_down_once_and_stays():
    p = plan(person(birth=1965, retire=2035, ss=30_000, ss_age=67), w=80_000)  # 67 in 2032
    _, r = answer(p)
    for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True):
        if y < 2035:
            assert v is None
        else:  # retired at 70 already: Social Security is in force from the first year
            assert v == 5_000_000, y
    p = plan(person(birth=1970, retire=2035, ss=30_000, ss_age=67), w=80_000)  # 67 in 2037
    _, r = answer(p)
    for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True):
        assert v == (None if y < 2035 else 8_000_000 if y < 2037 else 5_000_000), y


def test_social_security_above_the_withdrawal_gives_zero_not_a_negative():
    p = plan(person(birth=1970, retire=2035, ss=90_000, ss_age=67), w=40_000)
    _, r = answer(p)
    got = {y: v for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True)}
    assert got[2036] == 4_000_000 and got[2037] == 0 and got[2050] == 0


def test_two_people_step_down_twice_and_back_up_after_a_plan_to_age():
    a = person(birth=1970, retire=2035, plan_to=90, ss=20_000, ss_age=67)  # SS 2037..2060
    b = person(birth=1972, retire=2036, plan_to=80, ss=10_000, ss_age=65)  # SS 2037..2052
    p = plan(a, b, w=80_000)
    _, r = answer(p)
    got = {y: v for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True)}
    assert got[2034] is None
    assert got[2036] == 8_000_000
    assert got[2037] == 5_000_000  # both start in 2037
    assert got[2052] == 5_000_000 and got[2053] == 6_000_000  # b's amount stops after 80
    p2 = plan(
        person(birth=1970, retire=2035, plan_to=90, ss=20_000, ss_age=67),
        person(birth=1972, retire=2036, plan_to=80, ss=10_000, ss_age=62),  # SS 2034..2052
        w=80_000,
    )
    _, r2 = answer(p2)
    got2 = {y: v for y, v in zip(years_of(p2), r2["withdrawn"]["today"], strict=True)}
    assert got2[2035] == 7_000_000 and got2[2037] == 5_000_000  # two steps down
    assert got2[2053] == 6_000_000  # and a step up after the second person's plan-to age


def test_nominal_in_dollars_mode_is_the_median_of_the_amount_at_each_paths_prices():
    p = plan(person(birth=1970, retire=2035, ss=30_000, ss_age=67), w=80_000)
    res, r = answer(p)
    lv = levels(p)
    for t, y in enumerate(years_of(p)):
        if y < 2035:
            assert r["withdrawn"]["nominal"][t] is None
            continue
        amount = np.maximum(0.0, 80_000 * lv[:, t] - ss_in(p, y) * lv[:, t])
        assert r["withdrawn"]["nominal"][t] == cents(np.median(amount)), y


def reference_percent(p, start):
    """The test's own loop for percent mode: the planned amount per year and path."""
    ys = years_of(p)
    d = draws(TABLE, p, PATHS, len(ys))
    ret = MIX.stocks * d["stocks"] + MIX.bonds * d["bonds"] + MIX.bills * d["bills"]
    retire = max(min(q.retire_year for q in p.people), NOW)
    bal, level = np.full(PATHS, start), np.ones(PATHS)
    base = lvl_then = None
    planned = {}
    for t, y in enumerate(ys):
        if y < retire:
            flow = 0.0
        else:
            if base is None:
                base, lvl_then = p.withdrawal_percent / 100 * bal, level.copy()
            want = base * level / lvl_then
            ss = sum(
                q.ss_cents / 100 * level
                for q in p.people
                if q.ss_start_age <= y - q.birth_year <= q.plan_to_age
            )
            amount = np.maximum(0.0, want - ss)
            planned[y] = (amount, level.copy())
            flow = -amount
        bal = np.maximum(0.0, (bal + flow) * (1 + ret[:, t]))
        level = level * (1 + d["inflation"][:, t])
    return planned


def test_percent_mode_today_is_constant_until_social_security_and_is_the_median():
    p = plan(person(birth=1970, retire=2035, ss=20_000, ss_age=67), pct=4.0)  # SS from 2037
    _, r = answer(p)
    ref = reference_percent(p, 1_500_000.0)
    today = {y: v for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True)}
    assert today[2034] is None
    for y, (amount, level) in ref.items():
        assert today[y] == cents(np.median(amount / level)), y
    assert today[2035] == today[2036] and today[2037] != today[2036]
    assert today[2037] == today[2050]  # constant again once Social Security is in force


def test_percent_mode_already_retired_is_the_percent_of_the_starting_balance_less_ss():
    p = plan(person(birth=1960, retire=2025, ss=12_000, ss_age=67), pct=4.0)  # SS from 2027
    _, r = answer(p)
    for y, v in zip(years_of(p), r["withdrawn"]["today"], strict=True):
        assert v == 6_000_000 - 1_200_000, y  # 4% of 1,500,000 less 12,000


def test_a_plan_whose_every_path_fails_still_reports_the_planned_amounts():
    p = plan(person(birth=1965, retire=2030, plan_to=90), w=900_000)
    res, r = answer(p, start=100_000.0)
    assert res.success_rate == 0.0
    assert all(v == 90_000_000 for v in r["withdrawn"]["today"])
    assert r["withdrawn"]["nominal"][0] == 90_000_000


@pytest.mark.parametrize("sliders", [{}, {"stocks": 6.0, "inflation": 4.0}])
def test_the_other_fields_are_untouched_and_the_new_one_is_beside_them(sliders):
    p = plan(person(), w=80_000, savings=20_000, sliders=sliders)
    _, r = answer(p)
    assert set(r) == {"success_rate", "paths", "years", "ages", "nominal", "today", "withdrawn"}
    assert set(r["withdrawn"]) == {"nominal", "today"}
