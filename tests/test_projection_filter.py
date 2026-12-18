"""4.6: the plan's saved filter, through the engine's API on the four sample statements."""

import json
import logging
import re
from datetime import date

import pytest
import yaml

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.projection import plan as plan_file
from portfolio_xray.projection.history import shipped
from portfolio_xray.projection.mix import from_totals
from portfolio_xray.projection.simulate import mix_return, report, simulate

THIS = date.today().year
NAME = "Secret Name 7"
GONE = "The saved filter this plan uses is gone. Choose another on the plan's first line."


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


def keys(c):
    return [a["account_key"] for a in c.get("/filters").json()]


def save(c, name, **kw):
    assert c.post("/saved-filters", json={"name": name, **kw}).status_code == 200


def sums(c, **flt):
    d = c.get("/exposures", params=flt).json()
    i, k = d["columns"].index("value_cents"), d["columns"].index("asset_class")
    out: dict[str, int] = {}
    for r in d["rows"]:
        out[r[k]] = out.get(r[k], 0) + r[i]
    return out


def usable(c) -> list[str]:
    """The accounts with stocks, bonds or cash in them (others cannot start a run)."""
    out = []
    for k in keys(c):
        try:
            from_totals(sums(c, account=[k]))
        except Exception:  # noqa: BLE001, S112
            continue
        out.append(k)
    assert len(out) >= 3
    return out


def test_start_with_no_filter_is_what_get_projection_says(eng):
    g = eng.get("/projection").json()
    r = eng.get("/projection/start").json()
    n = len(keys(eng))
    assert r == {
        "filter": None, "start_cents": g["start_cents"], "mix": g["mix"],
        "unmapped_cents": g["unmapped_cents"], "accounts": n, "open_accounts": n,
    }  # fmt: skip


def test_start_mix_return_and_run_follow_the_filters_accounts(eng):
    a = usable(eng)[0]
    save(eng, NAME, accounts=[a])
    totals = sums(eng, account=[a])
    mix = from_totals(totals)
    r = eng.get("/projection/start", params={"filter": NAME}).json()
    assert r["start_cents"] == sum(totals.values())
    assert (r["accounts"], r["open_accounts"]) == (1, len(keys(eng)))
    assert r["mix"] == mix.weights() and r["unmapped_cents"] == mix.unmapped_cents
    got = eng.get("/projection/mix-return", params={"filter": NAME, "stocks": 8}).json()
    assert got == mix_return(shipped(), mix, {"stocks": 8.0})
    # a run: the simulation's own answer for that balance and mix; the file holds the name
    b = body(filter=NAME)
    res = eng.post("/projection/run", json=b)
    assert res.status_code == 200
    plan = plan_file.from_dict(b, THIS)
    want = report(simulate(shipped(), plan, sum(totals.values()) / 100.0, mix, this_year=THIS))
    assert res.json() == json.loads(json.dumps(want))
    plain = eng.post("/projection/run", json=body())
    assert plain.json() != res.json()
    assert "filter" not in yaml.safe_load(eng.paths.projection_file.read_text())["plans"][0]
    eng.post("/projection/run", json=b)
    assert eng.get("/projection").json()["plan"]["filter"] == NAME
    saved = yaml.safe_load(eng.paths.projection_file.read_text())["plans"][0]
    assert saved["filter"] == NAME


def test_a_run_without_a_filter_writes_no_key_and_get_projection_is_unchanged(eng):
    assert eng.post("/projection/run", json=body()).status_code == 200
    assert "filter" not in yaml.safe_load(eng.paths.projection_file.read_text())["plans"][0]
    g = eng.get("/projection").json()
    assert "filter" not in g["plan"]
    total = sum(sums(eng).values())
    assert g["start_cents"] == total  # all open accounts, whatever the plan holds


def refusal(r):
    assert r.status_code == 400, r.text
    assert r.json()["error"] == GONE
    assert NAME not in r.text and not re.search(r"\d", r.json()["error"])


def test_a_name_with_no_filter_is_refused_by_all_three_routes_and_nothing_is_saved(eng):
    eng.post("/projection/run", json=body())
    f = eng.paths.projection_file
    before = f.read_bytes()
    refusal(eng.get("/projection/start", params={"filter": NAME}))
    refusal(eng.get("/projection/mix-return", params={"filter": NAME}))
    refusal(eng.post("/projection/run", json=body(filter=NAME)))
    assert f.read_bytes() == before


def test_a_filter_whose_only_account_is_closed_is_refused_never_widened(eng):
    a = usable(eng)[0]
    save(eng, NAME, accounts=[a])
    eng.post("/projection/run", json=body(filter=NAME))
    f = eng.paths.projection_file
    before = f.read_bytes()
    eng.post(f"/accounts/{a}/close", json={})
    refusal(eng.get("/projection/start", params={"filter": NAME}))
    refusal(eng.get("/projection/mix-return", params={"filter": NAME}))
    refusal(eng.post("/projection/run", json=body(filter=NAME)))
    assert f.read_bytes() == before
    g = eng.get("/projection")  # a filter that is gone does not stop the page reading the plan
    assert g.status_code == 200 and g.json()["plan"]["filter"] == NAME


def test_a_filter_of_two_with_one_closed_counts_one_and_a_replaced_one_is_followed(eng):
    a, b_, c, *_ = usable(eng)
    save(eng, NAME, accounts=[a, b_])
    eng.post(f"/accounts/{a}/close", json={})
    r = eng.get("/projection/start", params={"filter": NAME}).json()
    assert r["accounts"] == 1 and r["start_cents"] == sum(sums(eng, account=[b_]).values())
    save(eng, NAME, accounts=[c])  # the same name, other accounts: the next run follows it
    r = eng.get("/projection/start", params={"filter": NAME}).json()
    assert r["start_cents"] == sum(sums(eng, account=[c]).values())


def test_a_filter_deleted_after_a_run_leaves_get_projection_answering(eng):
    a = usable(eng)[0]
    save(eng, NAME, accounts=[a])
    eng.post("/projection/run", json=body(filter=NAME))
    assert eng.delete(f"/saved-filters/{NAME}").status_code == 200
    g = eng.get("/projection")
    assert g.status_code == 200 and g.json()["plan"]["filter"] == NAME


def test_the_name_is_not_in_the_log_or_the_run_report(eng, caplog):
    a = usable(eng)[0]
    save(eng, NAME, accounts=[a])
    with caplog.at_level(logging.DEBUG):
        eng.get("/projection/start", params={"filter": NAME})
        res = eng.post("/projection/run", json=body(filter=NAME))
        eng.delete(f"/saved-filters/{NAME}")
        eng.post("/projection/run", json=body(filter=NAME))
    assert NAME not in caplog.text and NAME not in json.dumps(res.json())


def test_a_bad_name_is_a_plain_refusal_that_does_not_echo_it(eng):
    for bad in ("a/b", "x" * 61):
        r = eng.post("/projection/run", json=body(filter=bad))
        assert r.status_code in (400, 422) and bad not in r.text
