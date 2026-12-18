"""4.6 (k): a saved filter that selects nothing is never listed and is deleted from the file by
the engine. Offline, in-process engine on the sample statements."""

import pytest
import yaml

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.paths import INBOX_ENV


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    drop(c.paths, FID, WSC, WFR, WFA)
    c.post("/sync")
    wait_done(c)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def keys(c):
    return [a["account_key"] for a in c.get("/filters").json()]


def names(c):
    return [f["name"] for f in c.get("/saved-filters").json()]


def in_file(c):
    return [f["name"] for f in (yaml.safe_load(c.paths.filters_file.read_text()) or {})["filters"]]


def save(c, name, **kw):
    assert c.post("/saved-filters", json={"name": name, **kw}).status_code == 200


def reopen(c, key):
    with c.app.state.engine.db.write() as repo:
        repo.update_account(key, status="open", closed_on=None)


def test_a_filter_of_one_closed_account_is_gone_from_the_list_and_the_file_and_stays_gone(eng):
    a, b, *_ = keys(eng)
    save(eng, "Solo", accounts=[a])
    save(eng, "Other", accounts=[b])
    before = {f["name"]: f for f in eng.get("/saved-filters").json()}
    assert eng.post(f"/accounts/{a}/close", json={}).status_code == 200
    assert names(eng) == ["Other"] and in_file(eng) == ["Other"]
    assert eng.get("/saved-filters").json() == [before["Other"]]  # the other, unchanged
    reopen(eng, a)  # the account is open again: the filter does not come back
    assert names(eng) == ["Other"] and in_file(eng) == ["Other"]
    save(eng, "Solo", accounts=[a])  # made anew with an open account: present
    assert sorted(names(eng)) == ["Other", "Solo"]


def test_one_of_two_closed_keeps_the_filter_as_saved_and_an_institution_filter_stays(eng):
    a, b, *_ = keys(eng)
    save(eng, "Pair", accounts=[a, b])
    others = [o for o in eng.get("/filters").json() if o["account_key"] not in (a, b)]
    save(eng, "Inst", institutions=[others[0]["institution"]])  # held by accounts left open
    file_before = eng.paths.filters_file.read_bytes()
    assert eng.post(f"/accounts/{a}/close", json={}).status_code == 200
    assert sorted(names(eng)) == ["Inst", "Pair"]
    assert eng.paths.filters_file.read_bytes() == file_before  # nothing was rewritten
    (pair,) = [f for f in eng.get("/saved-filters").json() if f["name"] == "Pair"]
    assert pair["accounts"] == [a, b]


def test_a_filter_by_account_and_institution_with_the_account_closed_is_deleted(eng):
    a, *_ = keys(eng)
    inst = eng.get("/filters").json()[0]["institution"]
    save(eng, "Mixed", accounts=[a], institutions=[inst])  # judged box by box
    assert eng.post(f"/accounts/{a}/close", json={}).status_code == 200
    assert names(eng) == [] and in_file(eng) == []


def test_a_hand_written_file_with_a_closed_account_is_hidden_and_deleted_at_start(tmp_path):
    c = engine_client(tmp_path)
    drop(c.paths, FID, WSC, WFR, WFA)
    c.post("/sync")
    wait_done(c)
    a, b, *_ = keys(c)
    c.post(f"/accounts/{a}/close", json={})
    c.paths.filters_file.write_text(
        yaml.safe_dump(
            {
                "filters": [
                    {"name": "Dead", "accounts": [a], "account_types": [], "institutions": []},
                    {"name": "Live", "accounts": [b], "account_types": [], "institutions": []},
                ]
            }
        )
    )
    assert names(c) == ["Live"]  # hidden before anything prunes
    assert in_file(c) == ["Dead", "Live"]
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)
    again = engine_client(tmp_path)  # the engine starts: the file is pruned
    try:
        assert in_file(again) == ["Live"] and names(again) == ["Live"]
    finally:
        again.__exit__(None, None, None)


def test_an_account_type_filter_ends_when_no_open_account_has_the_type(eng):
    a, *_ = keys(eng)
    kind = next(o["account_type"] for o in eng.get("/filters").json() if o["account_key"] == a)
    holders = [o["account_key"] for o in eng.get("/filters").json() if o["account_type"] == kind]
    save(eng, "Kind", account_types=[kind])
    for k in holders[:-1]:
        eng.post(f"/accounts/{k}/close", json={})
    assert names(eng) == ["Kind"]  # one open account still has the type
    eng.post(f"/accounts/{holders[-1]}/close", json={})
    assert names(eng) == [] and in_file(eng) == []


def test_before_any_import_the_file_is_not_judged(tmp_path):
    c = engine_client(tmp_path)
    try:
        c.paths.config_dir.mkdir(parents=True, exist_ok=True)
        c.paths.filters_file.write_text(
            yaml.safe_dump({"filters": [{"name": "Early", "accounts": [], "institutions": ["x"]}]})
        )
        before = c.paths.filters_file.read_bytes()
        assert c.app.state.engine.writes.prune_filters() == 0
        assert c.paths.filters_file.read_bytes() == before
    finally:
        c.__exit__(None, None, None)
