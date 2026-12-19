"""4.8: the historical stress tests. `simulate` called directly, then through the API."""

import json
import re
from dataclasses import replace
from datetime import date

import numpy as np
import pytest
import yaml

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.projection import plan as plan_file
from portfolio_xray.projection.history import shipped
from portfolio_xray.projection.mix import Mix, from_totals
from portfolio_xray.projection.scenarios import STRETCHES, listing
from portfolio_xray.projection.simulate import apply_stretch, draws, report, simulate

THIS = date.today().year
TABLE = shipped()
MIX = Mix(0.6, 0.3, 0.1, 0, 1_000_000)


def make(age=60, plan_to=63, scenario=None, sliders=None, retire=None):
    return plan_file.from_dict(
        {
            "people": [{"birth_year": THIS - age, "retire_year": retire or THIS,
                        "plan_to_age": plan_to, "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 4_000_000,
            "sliders": sliders or {}, "scenario": scenario,
        },
        THIS,
    )  # fmt: skip


def row(year):
    i = TABLE.years.index(year)
    return {k: getattr(TABLE, k)[i] for k in ("stocks", "bonds", "bills", "inflation")}


@pytest.mark.parametrize("sliders", [{}, {"stocks": 3.0, "inflation": 6.0}])
def test_four_years_of_the_depression_are_the_tables_own_whatever_the_assumptions(sliders):
    plan = make(scenario={"key": "depression", "age": 60}, sliders=sliders)
    r = simulate(TABLE, plan, 1_000_000.0, MIX, paths=50, this_year=THIS)
    assert r.years == list(range(THIS, THIS + 4))
    # every path is the same: the percentiles agree
    assert np.array_equal(r.nominal["p10"], r.nominal["p50"])
    assert np.array_equal(r.nominal["p50"], r.nominal["p90"])
    balance, level, nominal, today = 1_000_000.0, 1.0, [], []
    for year in range(1929, 1933):
        v = row(year)
        ret = 0.6 * v["stocks"] + 0.3 * v["bonds"] + 0.1 * v["bills"]
        balance = max(0.0, (balance - 40_000.0 * level) * (1.0 + ret))
        level *= 1.0 + v["inflation"]
        nominal.append(balance)
        today.append(balance / level)
    assert r.nominal["p50"] == pytest.approx(nominal, rel=1e-9)
    assert r.today["p50"] == pytest.approx(today, rel=1e-9)


def test_the_stretch_is_not_shifted_so_the_assumptions_give_the_same_answer():
    a = simulate(
        TABLE, make(scenario={"key": "depression", "age": 60}), 1e6, MIX, 40, this_year=THIS
    )
    b = simulate(
        TABLE, make(scenario={"key": "depression", "age": 60}, sliders={"stocks": 0.0}),
        1e6, MIX, 40, this_year=THIS,
    )  # fmt: skip
    assert np.array_equal(a.nominal["p50"], b.nominal["p50"])


def test_in_the_middle_of_a_long_plan_every_other_year_is_drawn_as_without_it():
    plan = make(age=50, plan_to=95, retire=THIS + 15)
    with_it = replace(plan, scenario={"key": "seventies", "age": 66})
    years = list(range(THIS, plan.end_year() + 1))
    plain = draws(TABLE, plan, 200, len(years))
    d = draws(TABLE, with_it, 200, len(years))
    span = apply_stretch(TABLE, with_it, d, years)
    start = with_it.people[0].birth_year + 66
    assert span == (start, start + 8)
    for k in plain:
        outside = [t for t, y in enumerate(years) if not start <= y <= start + 8]
        assert np.array_equal(d[k][:, outside], plain[k][:, outside])
        inside = years.index(start)
        assert np.all(d[k][:, inside] == row(1973)[k])
    r = simulate(TABLE, with_it, 5e5, MIX, 200, this_year=THIS)
    base = simulate(TABLE, plan, 5e5, MIX, 200, this_year=THIS)
    assert r.scenario["without_success_rate"] == base.success_rate
    assert r.scenario["start_year"] == start and r.scenario["end_year"] == start + 8


def test_a_stretch_that_starts_two_years_before_the_end_covers_two_years():
    plan = make(age=60, plan_to=70, scenario={"key": "dotcom", "age": 68})
    r = simulate(TABLE, plan, 1e6, MIX, 20, this_year=THIS)
    assert r.scenario["start_year"] == THIS + 8 and r.scenario["end_year"] == THIS + 10
    assert r.scenario["first_year"] == 2000 and r.scenario["last_year"] == 2002


@pytest.mark.parametrize("key", list(STRETCHES))
def test_each_of_the_five_runs(key):
    plan = make(age=55, plan_to=90, retire=THIS + 5, scenario={"key": key, "age": 60})
    r = simulate(TABLE, plan, 1e6, MIX, 20, this_year=THIS)
    label, first, last = STRETCHES[key]
    assert r.scenario["label"] == label and (r.scenario["first_year"], r.scenario["last_year"]) == (
        first, last,
    )  # fmt: skip


def test_no_stretch_is_no_scenario_key_and_the_list_holds_the_tables_values():
    plain = report(simulate(TABLE, make(), 1e6, MIX, 20, this_year=THIS))
    assert "scenario" not in plain
    got = {s["key"]: s for s in listing(TABLE)}
    assert list(got) == list(STRETCHES)
    dep = got["depression"]
    assert [y["year"] for y in dep["years"]] == [1929, 1930, 1931, 1932]
    assert dep["years"][0]["stocks"] == pytest.approx(row(1929)["stocks"] * 100)
    assert dep["years"][0]["inflation"] == pytest.approx(row(1929)["inflation"] * 100)


# --- through the API -----------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    drop(c.paths, FID, WSC, WFR, WFA)
    c.post("/sync")
    assert wait_done(c, 180)["status"] == "done"
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def body(**over):
    b = {
        "people": [{"birth_year": THIS - 58, "retire_year": THIS + 4, "plan_to_age": 95,
                    "ss_cents": 3_000_000, "ss_start_age": 67}],
        "savings_cents": 2_000_000,
        "withdrawal_cents": 8_000_000,
    }  # fmt: skip
    b.update(over)
    return b


def own(eng, b):
    d = eng.get("/exposures").json()
    i, k = d["columns"].index("value_cents"), d["columns"].index("asset_class")
    totals: dict[str, int] = {}
    for r in d["rows"]:
        totals[r[k]] = totals.get(r[k], 0) + r[i]
    plan = plan_file.from_dict(b, THIS)
    res = simulate(TABLE, plan, sum(totals.values()) / 100.0, from_totals(totals), this_year=THIS)
    return json.loads(json.dumps(report(res)))


def test_a_run_without_a_stretch_has_none_in_the_answer_or_the_file(eng):
    r = eng.post("/projection/run", json=body())
    assert r.status_code == 200 and "scenario" not in r.json() and r.json() == own(eng, body())
    assert "scenario" not in yaml.safe_load(eng.paths.projection_file.read_text())["plans"][0]


def test_a_run_with_a_stretch_answers_the_fields_and_both_rates(eng):
    b = body(scenario={"key": "depression", "age": 62})
    r = eng.post("/projection/run", json=b)
    assert r.status_code == 200
    want = own(eng, b)
    assert r.json() == want
    s = r.json()["scenario"]
    assert (s["key"], s["label"], s["age"]) == ("depression", "Great Depression", 62)
    assert (s["first_year"], s["last_year"]) == (1929, 1932)
    assert (s["start_year"], s["end_year"]) == (THIS - 58 + 62, THIS - 58 + 62 + 3)
    assert s["without_success_rate"] == own(eng, body())["success_rate"]
    assert yaml.safe_load(eng.paths.projection_file.read_text())["plans"][0]["scenario"] == {
        "key": "depression", "age": 62,
    }  # fmt: skip
    g = eng.get("/projection").json()
    assert [x["key"] for x in g["scenarios"]] == list(STRETCHES)
    assert g["plan"]["scenario"] == {"key": "depression", "age": 62}


@pytest.mark.parametrize(
    "scenario",
    [{"key": "nope", "age": 62}, {"key": "dotcom", "age": 40}, {"key": "dotcom", "age": 99}],
)
def test_a_stretch_the_plan_cannot_have_is_refused_with_the_file_untouched(eng, scenario):
    eng.post("/projection/run", json=body())
    f = eng.paths.projection_file
    before = f.read_bytes()
    r = eng.post("/projection/run", json=body(scenario=scenario))
    assert r.status_code == 400 and r.json()["error"].endswith(".")
    assert not re.search(r"\d", r.json()["error"])
    assert f.read_bytes() == before
