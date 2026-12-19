"""Task 4.2 through the engine's API, on the four sample statements. Offline."""

import logging
import re
import stat
from datetime import date

import pytest

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.projection.history import load

THIS = date.today().year
UNMAPPED = {"Alternatives", "Other", "Unclassified"}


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


def plan_body(**over):
    body = {
        "people": [{"birth_year": THIS - 55, "retire_year": THIS + 10, "plan_to_age": 95,
                    "ss_cents": 3_000_000, "ss_start_age": 67}],
        "savings_cents": 2_000_000,
        "withdrawal_cents": 8_000_000,
    }  # fmt: skip
    body.update(over)
    return body


def exposure_rows(c):
    d = c.get("/exposures").json()
    i = {n: k for k, n in enumerate(d["columns"])}
    return d["rows"], i


def test_get_before_any_run(eng):
    r = eng.get("/projection").json()
    rows, i = exposure_rows(eng)
    assert r["plan"] is None
    assert r["start_cents"] == sum(x[i["value_cents"]] for x in rows) > 0
    assert sum(r["mix"][k] for k in ("stocks", "bonds", "bills")) == pytest.approx(1.0)
    assert r["unmapped_cents"] == sum(
        x[i["value_cents"]] for x in rows if x[i["asset_class"]] in UNMAPPED
    )
    t = load()
    for k, avg in t.averages.items():
        assert r["averages"][k]["simple"] == pytest.approx(avg * 100)
        assert r["averages"][k]["compounded"] < r["averages"][k]["simple"]
    assert round(r["averages"]["stocks"]["simple"], 2) == 11.85


def test_run_answers_saves_and_keeps_the_file(eng):
    r = eng.post("/projection/run", json=plan_body())
    assert r.status_code == 200, r.text
    res = r.json()
    n = len(res["years"])
    assert res["years"] == list(range(THIS, THIS - 55 + 95 + 1))
    assert res["paths"] == 10_000 and 0 <= res["success_rate"] <= 1
    assert res["ages"] == [[y - (THIS - 55) for y in res["years"]]]
    for kind in ("nominal", "today"):
        for q in ("p10", "p50", "p90"):
            col = res[kind][q]
            assert len(col) == n and all(isinstance(x, int) for x in col)
        assert all(a <= b <= c for a, b, c in zip(*(res[kind][q] for q in ("p10", "p50", "p90")),
                                                  strict=True))  # fmt: skip
    got = eng.get("/projection").json()["plan"]
    assert got["people"][0]["birth_year"] == THIS - 55 and got["withdrawal_cents"] == 8_000_000
    f = eng.paths.config_dir / "projection.yaml"
    assert stat.S_IMODE(f.stat().st_mode) & 0o077 == 0
    text = f.read_text()
    for a in eng.get("/filters").json():
        assert a["account_key"] not in text and a["label"] not in text
    assert not [p for p in f.parent.iterdir() if p.name.endswith(".tmp")]
    assert len(re.findall(r"^plans:", text, re.M)) == 1


def test_the_file_survives_a_purge(eng):
    eng.post("/projection/run", json=plan_body())
    before = (eng.paths.config_dir / "projection.yaml").read_bytes()
    assert eng.post("/purge", json={"overrides": True}).status_code == 200
    assert (eng.paths.config_dir / "projection.yaml").read_bytes() == before
    assert eng.get("/projection").json()["plan"] is not None


def test_a_second_run_replaces_the_one_entry(eng):
    eng.post("/projection/run", json=plan_body())
    eng.post("/projection/run", json=plan_body(savings_cents=0))
    assert eng.get("/projection").json()["plan"]["savings_cents"] == 0


def test_a_file_with_two_plans_is_refused_with_a_sentence(eng):
    (eng.paths.config_dir / "projection.yaml").write_text("plans: [{}, {}]\n")
    r = eng.get("/projection")
    assert r.status_code == 400 and r.json()["error"].endswith(".")


def test_sliders_are_saved_only_when_present(eng):
    eng.post("/projection/run", json=plan_body(sliders={"stocks": 9.85}))
    assert eng.get("/projection").json()["plan"]["sliders"] == {"stocks": 9.85}


def test_a_lower_stocks_slider_does_not_raise_the_success_rate(eng):
    a = eng.post("/projection/run", json=plan_body()).json()["success_rate"]
    b = eng.post("/projection/run", json=plan_body(sliders={"stocks": 5.0})).json()["success_rate"]
    assert b <= a


BAD = [
    {"people": []},
    {"people": [{"birth_year": 1971, "retire_year": 7654321, "plan_to_age": 95}]},
    {"people": [{"birth_year": 7654321, "retire_year": 2040}]},
    {"people": [{"birth_year": 1971, "retire_year": 2040, "plan_to_age": 7654321}]},
    {"people": [{"birth_year": 1971, "retire_year": 2040, "ss_start_age": 7654321}]},
    {"people": [{"birth_year": 1971, "retire_year": 2040, "ss_cents": -7654321}]},
    {"savings_cents": -7654321},
    {"withdrawal_cents": 7654321, "withdrawal_percent": 4.5},
    {"withdrawal_cents": None, "withdrawal_percent": None},
    {"withdrawal_cents": None, "withdrawal_percent": 7654.321},
    {"sliders": {"stocks": 7654.321}},
    {"sliders": {"inflation": -7654.321}},
    {"people": [{"birth_year": 1940, "retire_year": 2000, "plan_to_age": 60}]},  # ended
    {"people": [{"birth_year": 1971, "retire_year": 2300}]},
]


@pytest.mark.parametrize("over", BAD)
def test_a_bad_plan_is_refused_with_a_sentence_holding_no_digit(eng, over):
    r = eng.post("/projection/run", json=plan_body(**over))
    assert r.status_code in (400, 422), r.text
    err = r.json()["error"]
    assert err.endswith(".") and not re.search(r"\d", err), err
    assert eng.get("/projection").json()["plan"] is None  # nothing invalid was saved


def test_with_no_accounts_a_run_is_refused_with_a_sentence(empty):
    g = empty.get("/projection").json()
    assert g["start_cents"] == 0 and g["mix"] is None and g["unmapped_cents"] == 0
    r = empty.post("/projection/run", json=plan_body())
    assert r.status_code == 400 and not re.search(r"\d", r.json()["error"])


def test_nothing_about_a_run_is_logged_with_an_amount(eng, caplog):
    caplog.set_level(logging.DEBUG)
    eng.post("/projection/run", json=plan_body(savings_cents=1234567, withdrawal_cents=7654321))
    eng.post("/projection/run", json=plan_body(savings_cents=-1234567))  # refused
    for rec in caplog.records:
        msg = rec.getMessage()
        assert "1234567" not in msg and "7654321" not in msg


# --- task 4.2b ---------------------------------------------------------------------------------
def person_body(**over):
    p = {"birth_year": THIS - 55, "retire_year": THIS + 10, "plan_to_age": 95}
    p.update(over)
    return p


@pytest.mark.parametrize(
    "person",
    [
        person_body(birth_year=THIS + 1, retire_year=THIS + 40),  # born next year
        person_body(birth_year=THIS + 40, retire_year=THIS + 60),
        person_body(birth_year=THIS - 55, retire_year=THIS - 56),  # retires before birth
        person_body(birth_year=THIS - 55, retire_year=1900),
    ],
)
def test_years_that_cannot_be_are_refused_and_the_saved_plan_stays(eng, person):
    good = plan_body(savings_cents=111)
    assert eng.post("/projection/run", json=good).status_code == 200
    r = eng.post("/projection/run", json=plan_body(people=[person]))
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err.endswith(".") and not re.search(r"\d", err), err
    assert eng.get("/projection").json()["plan"]["savings_cents"] == 111
    assert eng.get("/projection").json()["plan"]["people"][0]["birth_year"] == THIS - 55


def test_a_second_person_with_bad_years_is_refused_too(eng):
    two = [person_body(), person_body(birth_year=THIS + 1, retire_year=THIS + 30)]
    assert eng.post("/projection/run", json=plan_body(people=two)).status_code == 400


def test_born_this_year_is_allowed(eng):
    p = person_body(birth_year=THIS, retire_year=THIS + 65, plan_to_age=95)
    assert eng.post("/projection/run", json=plan_body(people=[p])).status_code == 200


def test_a_plan_read_back_is_not_checked_against_the_clock():
    from portfolio_xray.projection import plan as pf

    old = {"people": [{"birth_year": THIS + 5, "retire_year": 1900}], "withdrawal_cents": 1}
    assert pf.from_dict(old).people[0].birth_year == THIS + 5  # no this_year: no clock check
    with pytest.raises(pf.PlanError):
        pf.from_dict(old, THIS)


UNREADABLE = {
    "two plans": "plans: [{}, {}]\n",
    "not yaml": "plans: [unclosed\n  : : {\n",
    "a list": "- 1\n- 2\n",
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_a_run_never_overwrites_a_file_it_cannot_read(eng, name):
    f = eng.paths.config_dir / "projection.yaml"
    f.write_text(UNREADABLE[name])
    before = f.read_bytes()
    g = eng.get("/projection")
    r = eng.post("/projection/run", json=plan_body())
    assert r.status_code == 400, r.text
    assert r.json()["error"].endswith(".") and not re.search(r"\d", r.json()["error"])
    if g.status_code == 400:  # the same sentence the read gives
        assert r.json()["error"] == g.json()["error"]
    assert f.read_bytes() == before
    assert not [p for p in f.parent.iterdir() if p.name.endswith(".tmp")]


def test_two_plans_give_the_same_sentence_on_get_and_run(eng):
    f = eng.paths.config_dir / "projection.yaml"
    f.write_text("plans: [{}, {}]\n")
    g = eng.get("/projection")
    r = eng.post("/projection/run", json=plan_body())
    assert g.status_code == r.status_code == 400 and g.json() == r.json()


@pytest.mark.parametrize("content", [None, "", "plans: []\n", "# only a comment\n"])
def test_a_missing_empty_or_zero_plan_file_is_written(eng, content):
    f = eng.paths.config_dir / "projection.yaml"
    if content is None:
        f.unlink(missing_ok=True)
    else:
        f.write_text(content)
    assert eng.post("/projection/run", json=plan_body()).status_code == 200
    import yaml

    assert len(yaml.safe_load(f.read_text())["plans"]) == 1


def test_a_one_plan_file_is_replaced_by_the_new_one(eng):
    eng.post("/projection/run", json=plan_body(savings_cents=5))
    assert eng.post("/projection/run", json=plan_body(savings_cents=6)).status_code == 200
    import yaml

    plans = yaml.safe_load((eng.paths.config_dir / "projection.yaml").read_text())["plans"]
    assert len(plans) == 1 and plans[0]["savings_cents"] == 6


def test_the_read_and_the_write_are_under_one_lock(eng):
    """A plan added to the file between the read and the write would be lost, so both happen
    while the projection lock is held."""
    w = eng.app.state.engine.writes
    seen = []
    from portfolio_xray.projection import plan as pf

    real_load, real_save = pf.read_file, pf.save

    def load(path):
        seen.append(("read", w._projection_mu.locked()))
        return real_load(path)

    def save(path, plan):
        seen.append(("save", w._projection_mu.locked()))
        return real_save(path, plan)

    pf.read_file, pf.save = load, save
    try:
        assert eng.post("/projection/run", json=plan_body()).status_code == 200
    finally:
        pf.read_file, pf.save = real_load, real_save
    # the write reads the file inside itself (to keep the named plans): both under the lock
    assert seen == [("save", True), ("read", True)]


# --- task 4.2c ---------------------------------------------------------------------------------
SENTENCE = "The projection file could not be read."
PROBLEM = "The saved plan could not be read; your next run replaces it."


def _snapshot(f):
    return sorted(p.name for p in f.iterdir()) if f.is_dir() else f.read_bytes()


@pytest.mark.parametrize("kind", ["bytes_0_255", "utf16", "folder"])
def test_a_file_that_cannot_be_read_at_all_is_a_sentence_never_an_exception(eng, kind):
    f = eng.paths.config_dir / "projection.yaml"
    if kind == "bytes_0_255":
        f.write_bytes(bytes(range(256)))
    elif kind == "utf16":
        f.write_bytes("plans: []\n".encode("utf-16"))
    else:
        f.mkdir()
        (f / "keep").write_text("x")
    before = _snapshot(f)
    g = eng.get("/projection")
    r = eng.post("/projection/run", json=plan_body())
    for resp in (g, r):
        assert resp.status_code == 400, resp.text
        assert resp.json() == {"error": SENTENCE}
    assert _snapshot(f) == before
    assert not [p for p in f.parent.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("entry", ["{birth_year: 1971, retire_year: 2040, ss_start_age: 50}", "{}"])
def test_one_entry_that_is_not_a_valid_plan_does_not_lock_the_view(eng, entry):
    f = eng.paths.config_dir / "projection.yaml"
    if entry == "{}":
        f.write_text("plans:\n- {}\n")
    else:
        f.write_text(
            "plans:\n- people:\n  - birth_year: 1971\n    retire_year: 2040\n    ss_start_age: 50\n"
            "  withdrawal_cents: 5000000\n"
        )
    g = eng.get("/projection")
    assert g.status_code == 200, g.text
    assert g.json()["plan"] is None and g.json()["plan_problem"] == PROBLEM
    assert g.json()["start_cents"] > 0  # the rest of the answer is there
    assert eng.post("/projection/run", json=plan_body(savings_cents=42)).status_code == 200
    after = eng.get("/projection").json()
    assert after["plan"]["savings_cents"] == 42 and after["plan_problem"] is None


def test_plan_problem_is_null_for_no_file_an_empty_file_and_a_good_plan(eng):
    f = eng.paths.config_dir / "projection.yaml"
    f.unlink(missing_ok=True)
    assert eng.get("/projection").json()["plan_problem"] is None
    f.write_text("")
    assert eng.get("/projection").json()["plan_problem"] is None
    eng.post("/projection/run", json=plan_body())
    g = eng.get("/projection").json()
    assert g["plan"] is not None and g["plan_problem"] is None


def test_two_entries_and_non_yaml_are_still_refused_with_the_file_untouched(eng):
    f = eng.paths.config_dir / "projection.yaml"
    for text in ("plans: [{}, {}]\n", "plans: [unclosed\n  : : {\n"):
        f.write_text(text)
        before = f.read_bytes()
        assert eng.get("/projection").status_code == 400
        assert eng.post("/projection/run", json=plan_body()).status_code == 400
        assert f.read_bytes() == before


def test_an_invalid_one_plan_file_is_its_own_error_class():
    from portfolio_xray.projection import plan as pf

    assert issubclass(pf.InvalidSavedPlan, pf.PlanError)
    assert pf.InvalidSavedPlan is not pf.PlanError


# --- task 4.3 (a): an infinite year in the file --------------------------------------------------
def test_an_infinite_birth_year_in_the_file_is_a_plan_problem_not_an_exception(eng):
    f = eng.paths.config_dir / "projection.yaml"
    f.write_text(
        "plans:\n- people:\n  - birth_year: .inf\n    retire_year: 2040\n"
        "  withdrawal_cents: 5000000\n"
    )
    g = eng.get("/projection")
    assert g.status_code == 200, g.text
    assert g.json()["plan"] is None and g.json()["plan_problem"]
    assert eng.post("/projection/run", json=plan_body(savings_cents=7)).status_code == 200
    after = eng.get("/projection").json()
    assert after["plan"]["savings_cents"] == 7 and after["plan_problem"] is None


def test_the_run_answers_the_planned_withdrawal_by_year_null_before_retirement(eng):
    res = eng.post("/projection/run", json=plan_body()).json()
    n = len(res["years"])
    w = res["withdrawn"]
    assert set(w) == {"nominal", "today"} and len(w["nominal"]) == len(w["today"]) == n
    retire = THIS + 10
    for y, nom, tod in zip(res["years"], w["nominal"], w["today"], strict=True):
        if y < retire:
            assert nom is None and tod is None
        else:
            assert isinstance(nom, int) and isinstance(tod, int) and nom >= tod >= 0


# --- 4.4b: a plan-to age below a person's age this year -------------------------------------
def person(age, to, **over):
    p = {"birth_year": THIS - age, "retire_year": THIS + 10, "plan_to_age": to,
         "ss_cents": 3_000_000, "ss_start_age": 67}  # fmt: skip
    p.update(over)
    return p


PASSED = {
    "one": [person(58, 50)],
    "first": [person(58, 50), person(55, 100)],
    "second": [person(55, 100), person(58, 50)],
}
EQUAL = {
    "one": [person(58, 58)],
    "first": [person(58, 58), person(55, 100)],
    "second": [person(55, 100), person(58, 58)],
}


@pytest.mark.parametrize("name", PASSED)
def test_a_plan_where_anyone_has_passed_their_plan_to_age_is_refused(eng, name):
    eng.post("/projection/run", json=plan_body())  # a saved plan to keep
    f = eng.paths.config_dir / "projection.yaml"
    before = f.read_bytes()
    r = eng.post("/projection/run", json=plan_body(people=PASSED[name]))
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err.endswith(".") and not re.search(r"\d", err)
    assert f.read_bytes() == before


@pytest.mark.parametrize("name", EQUAL)
def test_plan_to_equal_to_the_age_is_accepted(eng, name):
    r = eng.post("/projection/run", json=plan_body(people=EQUAL[name]))
    assert r.status_code == 200, r.text


def test_a_saved_file_with_such_a_plan_still_loads(eng):
    assert eng.post("/projection/run", json=plan_body(people=EQUAL["one"])).status_code == 200
    f = eng.paths.config_dir / "projection.yaml"
    f.write_text(f.read_text().replace("plan_to_age: 58", "plan_to_age: 50"))
    assert "plan_to_age: 50" in f.read_text()
    r = eng.get("/projection")
    assert r.status_code == 200 and r.json()["plan"]["people"][0]["plan_to_age"] == 50
