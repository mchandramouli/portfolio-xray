"""Task 4.3d (a, b): a slider is the compounded yearly return of its series; the mix's return."""

import re
from datetime import date

import numpy as np
import pytest

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.projection import simulate as sim
from portfolio_xray.projection.history import load
from portfolio_xray.projection.mix import Mix
from portfolio_xray.projection.plan import Person, Plan

TABLE = load()
NAMES = ("stocks", "bonds", "bills", "inflation")
THIS = date.today().year
STOCKS = Mix(1.0, 0.0, 0.0)


def series(name):
    return np.array(getattr(TABLE, name), dtype=float)


def cagr(x):  # the test's own: from the table, not from the code under test
    return float(np.exp(np.mean(np.log1p(x))) - 1.0)


VALUES = [-5, -2.5, 0, 1.5, 3, 4.53, 6, 8, 10.02, 12, 15, 17.5, 20]


@pytest.mark.parametrize("name", NAMES)
def test_a_shifted_series_compounds_to_the_value_by_one_amount(name):
    for v in VALUES:
        out = sim.shifted(TABLE, {name: float(v)})
        assert cagr(out[name]) == pytest.approx(v / 100.0, abs=1e-9), (name, v)
        d = out[name] - series(name)
        assert np.ptp(d) < 1e-12  # every year moved by the same amount
        for other in NAMES:
            if other != name:
                assert np.array_equal(out[other], series(other)), (name, other)


def test_stocks_at_8_is_not_the_plain_difference():
    out = sim.shifted(TABLE, {"stocks": 8.0})
    moved = float((out["stocks"] - series("stocks"))[0])
    plain = 0.08 - cagr(series("stocks"))
    assert moved != pytest.approx(plain, abs=1e-4) and abs(moved - plain) < 0.005


def test_no_slider_is_the_history_untouched():
    out = sim.shifted(TABLE, {})
    for n in NAMES:
        assert np.array_equal(out[n], series(n))


def test_the_ends_of_the_range_are_solved_or_refused_with_a_sentence_never_an_exception():
    for v in (-20.0, 40.0):
        for n in NAMES:
            try:
                out = sim.shifted(TABLE, {n: v})
            except sim.ShiftError as e:
                assert str(e).endswith(".") and not re.search(r"\d", str(e))
            else:
                assert cagr(out[n]) == pytest.approx(v / 100.0, abs=1e-9)
                assert out[n].min() > -1.0


def test_a_target_no_shift_can_reach_is_refused_with_a_sentence():
    x = np.array([0.1, 0.2])
    with pytest.raises(sim.ShiftError) as e:
        sim.solve_shift(x, float("nan"))
    assert str(e.value).endswith(".") and not re.search(r"\d", str(e.value))


def plan(sliders=None):
    p = Person(THIS - 55, THIS + 5, 90, 0, 67)
    return Plan((p,), 0, 6_000_000, None, dict(sliders or {}))


MIX = Mix(0.6, 0.3, 0.1)


def run(sliders=None):
    return sim.simulate(TABLE, plan(sliders), 1_500_000.0, MIX, this_year=THIS)


def test_lowering_stocks_lowers_the_success_rate_and_raising_inflation_lowers_it():
    base = run().success_rate
    assert run({"stocks": 4.0}).success_rate < base
    assert run({"inflation": 8.0}).success_rate < base


def test_a_slider_at_the_compounded_average_changes_the_answer_by_nothing_visible():
    avg = {n: cagr(series(n)) * 100 for n in NAMES}
    a, b = run(), run(avg)
    assert b.success_rate == a.success_rate
    np.testing.assert_allclose(a.nominal["p50"], b.nominal["p50"], rtol=1e-6)


# --- the mix's return -----------------------------------------------------------------------
def own_mix_return(mix, sliders):
    s = {}
    for n in NAMES:
        x = series(n)
        if n in sliders:  # the test's own solve: bisection on the table
            lo, hi = -1.0 - x.min() + 1e-12, 5.0
            for _ in range(200):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if cagr(x + mid) < sliders[n] / 100.0 else (lo, mid)
            x = x + (lo + hi) / 2
        s[n] = x
    r = mix.stocks * s["stocks"] + mix.bonds * s["bonds"] + mix.bills * s["bills"]
    return cagr(r) * 100, cagr(s["inflation"]) * 100


def test_mix_return_with_no_slider_is_history_and_the_mix_is_rebalanced_yearly():
    out = sim.mix_return(TABLE, MIX, {})
    want, infl = own_mix_return(MIX, {})
    assert out["compounded"] == pytest.approx(want, abs=1e-9) == pytest.approx(out["history"])
    weighted = sum(w * cagr(series(n)) * 100 for w, n in zip((0.6, 0.3, 0.1), NAMES, strict=False))
    assert abs(out["compounded"] - weighted) > 0.05  # not the weighted sum of three figures
    assert out["after_inflation"] == pytest.approx(((1 + want / 100) / (1 + infl / 100) - 1) * 100)


def test_mix_return_with_all_four_set():
    sl = {"stocks": 8.0, "bonds": 3.0, "bills": 2.0, "inflation": 4.0}
    out = sim.mix_return(TABLE, MIX, sl)
    want, infl = own_mix_return(MIX, sl)
    assert out["compounded"] == pytest.approx(want, abs=1e-7)
    assert out["history"] == pytest.approx(own_mix_return(MIX, {})[0], abs=1e-9)
    assert out["after_inflation"] == pytest.approx(
        ((1 + want / 100) / (1 + infl / 100) - 1) * 100, abs=1e-7
    )


# --- the route ------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


@pytest.fixture
def empty(tmp_path):
    c = engine_client(tmp_path)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


@pytest.fixture
def eng(empty):
    drop(empty.paths, FID, WSC, WFR, WFA)
    assert empty.post("/sync").json()["started"]
    assert wait_done(empty, 180)["status"] == "done"
    return empty


def mix_of(eng):
    m = eng.get("/projection").json()["mix"]
    return Mix(m["stocks"], m["bonds"], m["bills"])


def test_route_with_no_values_is_history(eng):
    r = eng.get("/projection/mix-return")
    assert r.status_code == 200, r.text
    got = r.json()
    want, infl = own_mix_return(mix_of(eng), {})
    assert got["compounded"] == pytest.approx(want, abs=1e-7) == pytest.approx(got["history"])
    assert set(got) == {"compounded", "history", "after_inflation"}


def test_route_with_all_four(eng):
    q = {"stocks": 8, "bonds": 3, "bills": 2, "inflation": 4}
    got = eng.get("/projection/mix-return", params=q).json()
    want, infl = own_mix_return(mix_of(eng), q)
    assert got["compounded"] == pytest.approx(want, abs=1e-7)
    assert got["after_inflation"] == pytest.approx(
        ((1 + want / 100) / (1 + infl / 100) - 1) * 100, abs=1e-7
    )


@pytest.mark.parametrize("q", [{"stocks": 41}, {"bonds": -21}, {"inflation": 1e9}])
def test_route_value_out_of_range_is_refused_with_a_sentence(eng, q):
    r = eng.get("/projection/mix-return", params=q)
    assert r.status_code in (400, 422)
    assert r.json()["error"].endswith(".") and not re.search(r"\d", r.json()["error"])


def test_route_writes_nothing_and_runs_no_simulation(eng, monkeypatch):
    f = eng.paths.config_dir / "projection.yaml"
    eng.post("/projection/run", json={
        "people": [{"birth_year": THIS - 55, "retire_year": THIS + 5, "plan_to_age": 95}],
        "withdrawal_cents": 6_000_000,
    })  # fmt: skip
    before = f.read_bytes()

    def boom(*a, **k):
        raise AssertionError("simulate was called")

    monkeypatch.setattr(sim, "simulate", boom)
    assert eng.get("/projection/mix-return", params={"stocks": 7}).status_code == 200
    assert f.read_bytes() == before


def test_route_with_no_accounts_gives_the_sentence_the_view_already_gets(empty):
    g = empty.get("/projection").json()
    r = empty.get("/projection/mix-return")
    assert r.status_code == 400 and r.json()["error"].endswith(".")
    assert g["mix"] is None
