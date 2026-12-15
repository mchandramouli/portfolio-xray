"""Task 4.2: the simulation, by hand on a one-row table, then on the shipped table."""

import time

import numpy as np
import pytest

from portfolio_xray.projection.history import History, load
from portfolio_xray.projection.mix import Mix
from portfolio_xray.projection.plan import Person, Plan
from portfolio_xray.projection.simulate import draws, simulate

NOW = 2030
STOCKS = Mix(stocks=1.0, bonds=0.0, bills=0.0)


def one_row(ret=0.05, infl=0.0) -> History:
    return History((2000,), (ret,), (ret,), (ret,), (infl,))


def person(birth=1960, retire=2030, plan_to=72, ss=0, ss_age=67):
    return Person(birth, retire, plan_to, ss * 100, ss_age)


def plan(*people, savings=0, w=None, pct=None, sliders=None):
    return Plan(
        tuple(people), savings * 100, None if w is None else w * 100, pct, dict(sliders or {})
    )


def run(table, p, start=1_000_000.0, mix=STOCKS, paths=50):
    return simulate(table, p, start, mix, paths=paths, this_year=NOW)


def assert_all(res, expected, key="nominal"):
    for q in ("p10", "p50", "p90"):
        np.testing.assert_allclose(getattr(res, key)[q], expected, rtol=0, atol=1e-6)


def test_1_five_percent_three_years_by_hand():
    res = run(one_row(0.05), plan(person(), w=50_000))
    assert res.years == [2030, 2031, 2032]
    assert_all(res, [997_500.00, 994_875.00, 992_118.75])
    assert res.success_rate == 1.0 and res.paths == 50


def test_2_zero_return_the_path_fails_in_the_third_year():
    res = run(one_row(0.0), plan(person(plan_to=74), w=400_000))
    assert_all(res, [600_000, 200_000, 0, 0, 0])
    assert res.success_rate == 0.0


def test_3_inflation_raises_the_withdrawal_and_today_dollars_divide_by_the_price_level():
    res = run(one_row(0.0, 0.02), plan(person(), w=50_000))
    nominal = [950_000, 950_000 - 51_000, 899_000 - 52_020]
    assert_all(res, nominal)
    level = [1.02, 1.02**2, 1.02**3]  # after each year's step 5
    assert_all(res, [n / p for n, p in zip(nominal, level, strict=True)], "today")


def test_4_percent_mode_is_a_share_of_the_balance_in_the_retirement_year_then_inflation():
    res = run(one_row(0.0, 0.02), plan(person(retire=2031), pct=5.0))
    # 2030 nothing; 2031: 5% of 1,000,000 at that year's prices; 2032: 2% more
    assert_all(res, [1_000_000, 950_000, 950_000 - 51_000])


def test_5_savings_stop_at_the_first_retirement_year():
    res = run(one_row(0.0), plan(person(plan_to=74, retire=2032), savings=10_000, w=20_000),
              start=100_000)  # fmt: skip
    assert_all(res, [110_000, 120_000, 100_000, 80_000, 60_000])


def test_6a_social_security_starts_at_its_age():
    res = run(one_row(0.0), plan(person(plan_to=74, ss=30_000, ss_age=72), w=50_000))
    assert_all(res, [950_000, 900_000, 880_000, 860_000, 840_000])


def test_6b_social_security_stops_after_the_plan_to_age():
    a = person(plan_to=71, ss=30_000, ss_age=70)  # ages 70 and 71: 2030 and 2031
    b = person(plan_to=73)  # keeps the plan going to 2033
    res = run(one_row(0.0), plan(a, b, w=50_000))
    assert res.years == [2030, 2031, 2032, 2033]
    assert_all(res, [980_000, 960_000, 910_000, 860_000])


def test_6c_social_security_above_the_withdrawal_takes_nothing_out_and_adds_nothing():
    res = run(one_row(0.0), plan(person(ss=30_000, ss_age=62), w=20_000))
    assert_all(res, [1_000_000] * 3)


def test_7_two_people_retire_at_the_earlier_year_and_end_at_the_later_plan_to_age():
    a = person(birth=1960, retire=2032, plan_to=73)  # to 2033
    b = person(birth=1962, retire=2031, plan_to=70)  # to 2032
    res = run(one_row(0.0), plan(a, b, savings=10_000, w=20_000))
    assert res.years == [2030, 2031, 2032, 2033]
    assert_all(res, [1_010_000, 990_000, 970_000, 950_000])
    assert res.ages == [[70, 71, 72, 73], [68, 69, 70, 71]]


def test_retired_already_when_the_retirement_year_is_past():
    res = run(one_row(0.0), plan(person(retire=2020), savings=10_000, w=20_000))
    assert_all(res, [980_000, 960_000, 940_000])


def test_failed_paths_stay_at_zero():
    res = run(one_row(0.0), plan(person(plan_to=75), w=600_000))
    assert_all(res, [400_000, 0, 0, 0, 0, 0])


# --- the shipped table ---------------------------------------------------------------------
TABLE = load()
LONG = plan(person(birth=1970, retire=2030, plan_to=95, ss=30_000, ss_age=67), w=60_000)


def test_same_plan_twice_gives_equal_answers():
    a = simulate(TABLE, LONG, 1_500_000.0, STOCKS, this_year=NOW)
    b = simulate(TABLE, LONG, 1_500_000.0, STOCKS, this_year=NOW)
    assert a.success_rate == b.success_rate
    for q in ("p10", "p50", "p90"):
        assert np.array_equal(a.nominal[q], b.nominal[q]) and np.array_equal(a.today[q], b.today[q])


def test_sliders_at_the_historical_averages_equal_no_sliders():
    avg = {k: v * 100 for k, v in TABLE.averages.items()}
    with_sliders = Plan(LONG.people, 0, LONG.withdrawal_cents, None, avg)
    a = simulate(TABLE, LONG, 1_500_000.0, STOCKS, this_year=NOW)
    b = simulate(TABLE, with_sliders, 1_500_000.0, STOCKS, this_year=NOW)
    assert a.success_rate == b.success_rate
    np.testing.assert_allclose(a.nominal["p50"], b.nominal["p50"], rtol=1e-9)


def test_a_stocks_slider_two_points_down_lowers_drawn_stock_returns_by_two_points():
    base = draws(TABLE, LONG, paths=2_000, years=40)
    slid = draws(TABLE, Plan(LONG.people, 0, LONG.withdrawal_cents, None, {"stocks": 9.85}),
                 paths=2_000, years=40)  # fmt: skip
    # 9.85 is the average 11.85 less two points, to the two decimals the page shows
    assert base["stocks"].mean() - slid["stocks"].mean() == pytest.approx(0.02, abs=5e-5)
    exact = Plan(LONG.people, 0, LONG.withdrawal_cents, None,
                 {"stocks": TABLE.averages["stocks"] * 100 - 2})  # fmt: skip
    low = draws(TABLE, exact, paths=2_000, years=40)
    assert base["stocks"].mean() - low["stocks"].mean() == pytest.approx(0.02, abs=1e-12)
    for k in ("bonds", "bills", "inflation"):
        assert np.array_equal(base[k], slid[k])


def test_inflation_one_point_higher_changes_nothing_but_prices():
    hot = Plan(LONG.people, 0, LONG.withdrawal_cents, None,
               {"inflation": TABLE.averages["inflation"] * 100 + 1})  # fmt: skip
    base, shifted = draws(TABLE, LONG, 2_000, 40), draws(TABLE, hot, 2_000, 40)
    for k in ("stocks", "bonds", "bills"):
        assert np.array_equal(base[k], shifted[k])  # nominal returns, element for element
    assert shifted["inflation"].mean() - base["inflation"].mean() == pytest.approx(0.01, abs=1e-12)
    a = simulate(TABLE, LONG, 1_500_000.0, STOCKS, this_year=NOW)
    b = simulate(TABLE, hot, 1_500_000.0, STOCKS, this_year=NOW)
    assert b.success_rate <= a.success_rate


def test_ten_thousand_paths_of_sixty_years_take_under_two_seconds():
    p = plan(person(birth=1970, retire=2030, plan_to=120, ss=30_000), w=60_000)  # 2030..2090
    t = time.perf_counter()
    res = simulate(TABLE, p, 1_500_000.0, STOCKS, this_year=NOW)
    assert len(res.years) == 61 and time.perf_counter() - t < 2.0
