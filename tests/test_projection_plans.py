"""4.7: named plans in projection.yaml, through the engine's API on the four samples."""

import json
import logging
from datetime import date

import pytest
import yaml

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.projection import plan as plan_file

THIS = date.today().year
SECRET = "Secret Plan 9"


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
        "people": [{"birth_year": THIS - 55, "retire_year": THIS + 10, "plan_to_age": 95,
                    "ss_cents": 3_000_000, "ss_start_age": 67}],
        "savings_cents": 2_000_000,
        "withdrawal_cents": 8_000_000,
    }  # fmt: skip
    b.update(over)
    return b


def entries(c):
    return yaml.safe_load(c.paths.projection_file.read_text())["plans"]


def named(c):
    return {e["name"]: e for e in entries(c) if "name" in e}


def working(c):
    (w,) = [e for e in entries(c) if "name" not in e]
    return w


def save(c, name, **over):
    return c.post("/projection/plans", json={"name": name, "plan": body(**over)})


def norm(b):
    """What the engine stores for a body: the plan read back and written."""
    return plan_file.from_dict(b, THIS).to_dict()


def test_a_file_from_before_is_the_working_copy_and_a_run_rewrites_it_as_it_always_did(eng):
    f = eng.paths.projection_file
    old = {"plans": [{**norm(body()), "savings_cents": 1}]}
    f.write_text(plan_file.HEADER + yaml.safe_dump(old, sort_keys=False))
    g = eng.get("/projection").json()
    assert g["plan"]["savings_cents"] == 1 and g["plans"] == [] and "from_plan" not in g["plan"]
    assert eng.post("/projection/run", json=body()).status_code == 200
    want = plan_file.HEADER + yaml.safe_dump({"plans": [norm(body())]}, sort_keys=False)
    assert f.read_text() == want
    assert "name" not in want and "from_plan" not in want


def test_save_lists_the_plan_makes_it_the_working_copy_and_simulates_nothing(eng, monkeypatch):
    import portfolio_xray.projection.simulate as sim

    calls = []
    real = sim.simulate
    monkeypatch.setattr(sim, "simulate", lambda *a, **k: calls.append(1) or real(*a, **k))
    r = save(eng, "A")
    assert r.status_code == 200 and r.json() == {"saved": "A"}
    g = eng.get("/projection").json()
    assert g["plans"] == [{"name": "A", "plan": norm(body())}]
    assert g["plan"] == {**norm(body()), "from_plan": "A"}
    assert calls == []


def test_a_run_never_changes_a_named_plan_and_a_second_save_replaces_it(eng):
    save(eng, "A")
    a_before = named(eng)["A"]
    run = eng.post("/projection/run", json=body(savings_cents=1, from_plan="A"))
    assert run.status_code == 200
    assert named(eng)["A"] == a_before
    assert working(eng)["savings_cents"] == 1 and working(eng)["from_plan"] == "A"
    save(eng, "A", savings_cents=7)
    assert named(eng)["A"]["savings_cents"] == 7 and len(named(eng)) == 1
    save(eng, "B", savings_cents=9)  # "Save as": A is untouched
    assert named(eng)["A"]["savings_cents"] == 7 and named(eng)["B"]["savings_cents"] == 9
    assert [n for n in named(eng)] == ["A", "B"]  # the file's order


def test_delete_removes_one_keeps_the_rest_and_unlinks_the_working_copy(eng):
    save(eng, "A")
    save(eng, "B")
    eng.post("/projection/run", json=body(from_plan="A"))
    assert eng.delete("/projection/plans/A").status_code == 200
    assert list(named(eng)) == ["B"]
    assert "from_plan" not in working(eng)
    miss = eng.delete("/projection/plans/A")
    assert miss.status_code == 404 and miss.json()["error"].endswith(".")
    eng.post("/projection/run", json=body(from_plan="B"))
    eng.delete("/projection/plans/B")
    assert "from_plan" not in working(eng) and named(eng) == {}


REFUSED = {
    "passed": dict(people=[{"birth_year": THIS - 58, "retire_year": THIS + 3, "plan_to_age": 50,
                            "ss_cents": 0, "ss_start_age": 67}]),
    "ss age": dict(people=[{"birth_year": THIS - 55, "retire_year": THIS + 3, "plan_to_age": 90,
                            "ss_cents": 0, "ss_start_age": 40}]),
    "negative": dict(savings_cents=-1),
    "both withdrawals": dict(withdrawal_percent=4.0),
    "slider": dict(sliders={"stocks": 99.0}),
    "gone filter": dict(filter="No such filter"),
}  # fmt: skip


@pytest.mark.parametrize("case", REFUSED)
def test_a_plan_a_run_would_refuse_is_not_saved_and_the_file_is_untouched(eng, case):
    save(eng, "A")
    f = eng.paths.projection_file
    before = f.read_bytes()
    r = save(eng, "Z", **REFUSED[case])
    assert r.status_code in (400, 422), r.text
    assert f.read_bytes() == before
    if r.status_code == 400:
        err = r.json()["error"]
        assert err.endswith(".") and "Z" not in err.split()


@pytest.mark.parametrize("name", ["default", "Default", "DEFAULT", "", "  ", "a/b", "x" * 61])
def test_a_bad_name_is_refused_with_the_file_untouched(eng, name):
    save(eng, "A")
    f = eng.paths.projection_file
    before = f.read_bytes()
    r = save(eng, name)
    assert r.status_code in (400, 422) and f.read_bytes() == before


def test_a_fifty_first_plan_is_refused_and_a_fiftieth_replacement_is_not(eng):
    for i in range(50):
        assert save(eng, f"P{i}").status_code == 200
    before = eng.paths.projection_file.read_bytes()
    r = save(eng, "One more")
    assert r.status_code == 400 and r.json()["error"].endswith(".")
    assert eng.paths.projection_file.read_bytes() == before
    assert save(eng, "P7", savings_cents=3).status_code == 200  # replacing one is fine


def test_a_file_with_two_unnamed_entries_or_one_name_twice_is_refused_everywhere(eng):
    f = eng.paths.projection_file
    one = norm(body())
    for plans in ([one, one], [{**one, "name": "A"}, {**one, "name": "A"}]):
        f.write_text(yaml.safe_dump({"plans": plans}))
        before = f.read_bytes()
        assert eng.get("/projection").status_code == 400
        assert save(eng, "Q").status_code == 400
        assert eng.post("/projection/run", json=body()).status_code == 400
        assert f.read_bytes() == before


def test_a_named_entry_made_invalid_by_hand_is_left_out_and_the_others_listed(eng):
    save(eng, "A")
    save(eng, "B")
    f = eng.paths.projection_file
    data = yaml.safe_load(f.read_text())
    for e in data["plans"]:
        if e.get("name") == "A":
            e["people"] = "broken"
    f.write_text(yaml.safe_dump(data, sort_keys=False))
    g = eng.get("/projection").json()
    assert [p["name"] for p in g["plans"]] == ["B"] and g["plans_left_out"] == 1
    eng.post("/projection/run", json=body())  # a run keeps the broken entry as it is
    assert named(eng)["A"]["people"] == "broken"


def test_a_name_is_never_in_the_log_or_an_error(eng, caplog):
    with caplog.at_level(logging.DEBUG):
        r1 = save(eng, SECRET)
        eng.post("/projection/run", json=body(from_plan=SECRET))
        bad = save(eng, SECRET, savings_cents=-1)
        eng.delete(f"/projection/plans/{SECRET}")
        miss = eng.delete(f"/projection/plans/{SECRET}")
    assert SECRET not in caplog.text
    assert SECRET not in bad.text and SECRET not in miss.text
    assert json.loads(r1.text) == {"saved": SECRET}  # the name is the person's own answer


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_an_empty_or_long_name_says_plan_not_filter_and_holds_no_digit(eng, name):
    from portfolio_xray.saved_filters import MAX_NAME

    assert MAX_NAME == 60  # the sentence says sixty
    save(eng, "A")
    before = eng.paths.projection_file.read_bytes()
    r = save(eng, name)
    assert r.status_code == 400
    assert r.json()["error"] == "A plan name cannot be empty or longer than sixty characters."
    assert eng.paths.projection_file.read_bytes() == before
    assert save(eng, "x" * 60).status_code == 200  # the longest allowed


def test_a_name_with_a_slash_says_plan(eng):
    r = save(eng, "a/b")
    assert r.json()["error"] == "A plan name cannot hold a slash or a control character."
