"""3.38 (f): named filters in filters.yaml, by account key. Offline, in-process engine."""

import pytest
import yaml

from engine_helpers import FID, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray import saved_filters
from portfolio_xray.paths import INBOX_ENV


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    drop(c.paths, FID, WSC, WFR)
    c.post("/sync")
    wait_done(c)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def keys(c):
    return [a["account_key"] for a in c.get("/filters").json()]


def total_for(c, **params):
    rows = c.get("/exposures", params=params).json()
    i = rows["columns"].index("value_cents")
    return sum(r[i] for r in rows["rows"])


def test_a_saved_filter_round_trips_and_its_total_is_the_engines_total_for_those_filters(eng):
    a, b, *_ = keys(eng)
    body = {"name": "Two accounts", "accounts": [a, b], "account_types": [], "institutions": []}
    assert eng.post("/saved-filters", json=body).status_code == 200
    (f,) = eng.get("/saved-filters").json()
    assert f == {
        "name": "Two accounts",
        "accounts": [a, b],
        "account_types": [],
        "institutions": [],
    }
    want = total_for(eng, account=[a, b])
    assert want == total_for(eng, account=f["accounts"]) and want > 0
    assert want < total_for(eng)


def test_a_name_that_exists_is_replaced_in_its_place_and_delete_removes_it(eng):
    a, b, c, *_ = keys(eng)
    for acc in ([a], [b]):
        eng.post("/saved-filters", json={"name": "Mine", "accounts": acc})
    eng.post("/saved-filters", json={"name": "Other", "institutions": ["fidelity"]})
    eng.post("/saved-filters", json={"name": "Mine", "accounts": [c]})
    got = eng.get("/saved-filters").json()
    assert [(f["name"], f["accounts"]) for f in got] == [("Mine", [c]), ("Other", [])]
    assert eng.delete("/saved-filters/Mine").status_code == 200
    assert [f["name"] for f in eng.get("/saved-filters").json()] == ["Other"]
    gone = eng.delete("/saved-filters/Mine")
    assert gone.status_code == 400 and "no saved filter" in gone.json()["error"]


def test_the_file_holds_keys_types_and_institutions_and_no_label_number_amount_or_contact(eng):
    eng.post("/settings/contact", json={"contact": "Test Person person@example.invalid"})
    a, b, *_ = keys(eng)
    eng.post("/saved-filters", json={"name": "F", "accounts": [a, b], "account_types": ["IRA"],
                                     "institutions": ["fidelity"]})  # fmt: skip
    text = eng.paths.filters_file.read_text()
    data = yaml.safe_load(text)
    assert set(data) == {"filters"} and set(data["filters"][0]) == {
        "name",
        "accounts",
        "account_types",
        "institutions",
    }
    for acct in eng.get("/filters").json():  # no label, from the engine's own answer
        assert acct["label"] not in text
    assert "example.invalid" not in text and "person@" not in text
    assert "$" not in text and "value" not in text


@pytest.mark.parametrize(
    "bad",
    [
        {"name": ""},
        {"name": "x" * 61},
        {"name": "a/b"},
        {"name": "F", "accounts": ["Fidelity …2345"]},  # a label is not a key
        {"name": "F", "accounts": ["123456789"]},  # nor is a number
        {"name": "F", "account_types": ["Brokerage?"]},
        {"name": "F", "institutions": ["Fidelity Investments, 1234"]},
    ],
)
def test_a_label_a_number_or_a_bad_value_is_refused_and_nothing_is_written(eng, bad):
    r = eng.post("/saved-filters", json=bad)
    assert r.status_code in (400, 422), r.text
    assert not eng.paths.filters_file.exists()


def test_closing_one_account_leaves_the_filter_valid_for_the_other(eng):
    a, b, *_ = keys(eng)
    eng.post("/saved-filters", json={"name": "Pair", "accounts": [a, b]})
    eng.post(f"/accounts/{a}/close", json={})
    (f,) = eng.get("/saved-filters").json()
    assert f["accounts"] == [a, b]  # the file is not rewritten behind the user's back
    from portfolio_xray.ui import frames as fr

    open_now = {x["account_key"]: x["label"] for x in eng.get("/filters").json()}
    applied = fr.applied_filter(f, open_now, ["IRA"], ["fidelity"])
    assert applied["accounts"] == [b]  # the closed one is skipped
    assert total_for(eng, account=applied["accounts"]) == total_for(eng, account=[b])


def test_a_purge_leaves_filters_yaml_byte_for_byte(eng):
    a, *_ = keys(eng)
    eng.post("/saved-filters", json={"name": "Keep", "accounts": [a], "account_types": ["IRA"]})
    before = eng.paths.filters_file.read_bytes()
    assert eng.post("/purge", json={"overrides": True}).status_code == 200
    assert eng.paths.filters_file.read_bytes() == before
    assert eng.get("/saved-filters").json() == []  # nothing is open to select, so none is listed


def test_an_unreadable_file_is_a_plain_sentence_not_a_crash(eng):
    eng.paths.config_dir.mkdir(parents=True, exist_ok=True)
    eng.paths.filters_file.write_text("filters: [: nope")
    r = eng.get("/saved-filters")
    assert r.status_code == 400 and "could not be read" in r.json()["error"]
    with pytest.raises(saved_filters.FilterError):
        saved_filters.load(eng.paths.filters_file)


def test_filters_yaml_is_owner_only_like_the_other_config_files(eng):
    a, *_ = keys(eng)
    eng.post("/saved-filters", json={"name": "Mine", "accounts": [a]})
    assert eng.paths.filters_file.stat().st_mode & 0o077 == 0
    assert eng.paths.config_dir.stat().st_mode & 0o077 == 0
