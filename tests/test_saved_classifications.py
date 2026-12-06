"""3.38 (a) to (c): read, change and remove saved classifications. Offline, in-process engine,
the four samples, no overrides file to begin with."""

import pytest
import yaml

from engine_helpers import FID, WFA, WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.paths import INBOX_ENV

NAME = "VANG 500 INDEX TRUST"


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


def total(c):
    r = c.app.state.engine.db.reader()
    return r.execute("SELECT COALESCE(SUM(value_cents),0) FROM v_current_exposures").fetchone()[0]


def held(c, description=NAME):
    return next(u for u in c.get("/unclassified").json() if u["description"] == description)


def entries(c):
    path = c.paths.overrides_file
    return (yaml.safe_load(path.read_text()) or {}).get("overrides", []) if path.exists() else []


def method_value(c, security_like, method=None):
    """Dollars in the current exposures of the holding named `security_like`, by its source."""
    r = c.app.state.engine.db.reader()
    return r.execute(
        "SELECT COALESCE(SUM(value_cents),0) FROM v_current_exposures WHERE source_holding = ?",
        (security_like,),
    ).fetchone()[0]


def save(c, h, ticker, **extra):
    body = {"cusip": h["cusip"], "description": h["description"], "proxy": ticker, **extra}
    r = c.post("/classify", json={k: v for k, v in body.items() if v})
    assert r.status_code == 200, r.text
    return r.json()


def test_saving_a_key_that_has_an_entry_leaves_one_entry_for_it(eng):
    """(c), written before any change: record what happens today."""
    h = held(eng)
    before_total = total(eng)
    save(eng, h, "VOO")
    first = [e for e in entries(eng) if list(e["match"].values())[0].upper() == h["cusip"].upper()]
    assert [e["proxy"] for e in first] == ["VOO"]
    save(eng, h, "VTI")  # the same holding, another ticker
    again = [e for e in entries(eng) if list(e["match"].values())[0].upper() == h["cusip"].upper()]
    assert [e["proxy"] for e in again] == ["VTI"]  # one entry, the new ticker: not two
    assert len(entries(eng)) == len(first) == 1
    assert total(eng) == before_total  # the portfolio total never moved


def exposure_rows(c, h):
    r = c.app.state.engine.db.reader()
    return sorted(
        tuple(x)
        for x in r.execute(
            "SELECT method, asset_class, underlying_name, value_cents FROM v_current_exposures "
            "WHERE source_holding LIKE ? ORDER BY 1,2,3,4",
            (f"%{h['description'][:12]}%",),
        )
    )


def test_a_second_save_changes_the_exposures_and_the_value_is_unchanged(eng):
    h = held(eng)
    value = h["value_cents"]
    save(eng, h, "VOO")
    a = exposure_rows(eng, h)
    save(eng, h, "BND")  # a bond fund: the rows must differ from the stock fund's
    b = exposure_rows(eng, h)
    assert a and b and a != b  # the exposures follow the newest save
    assert sum(r[3] for r in a) == sum(r[3] for r in b) == value  # to the cent, both times


def test_a_save_in_other_case_or_with_spaces_still_replaces_the_entry(eng):
    h = held(eng)
    save(eng, h, "VOO")
    low = {"cusip": f"  {h['cusip'].lower()} ", "proxy": "vti"}
    assert eng.post("/classify", json=low).status_code == 200
    assert len(entries(eng)) == 1 and entries(eng)[0]["proxy"] == "VTI"


# --- (a) read, (b) remove --------------------------------------------------------------------
def unclassified_value(c, description):
    return sum(
        u["value_cents"] for u in c.get("/unclassified").json() if u["description"] == description
    )


def test_get_classifications_lists_an_entry_with_its_holding_and_value(eng):
    h = held(eng)
    assert eng.get("/classifications").json() == []
    save(eng, h, "VOO")
    (e,) = eng.get("/classifications").json()
    assert (e["key"], e["value"], e["proxy"], e["status"]) == (
        "cusip",
        h["cusip"],
        "VOO",
        "confirmed",
    )
    assert e["description"] == h["description"]
    assert e["value_cents"] == h["value_cents"]  # the same dollars it had as Unclassified
    assert e["rows"] == []


def test_remove_returns_the_holding_to_unclassified_at_the_same_value_and_the_total_is_unmoved(eng):
    h = held(eng)
    before = total(eng)
    save(eng, h, "VOO")
    assert unclassified_value(eng, h["description"]) == 0
    assert total(eng) == before
    r = eng.delete("/classifications", params={"key": "cusip", "value": h["cusip"]})
    assert r.status_code == 200 and r.json()["snapshots"] >= 1
    assert unclassified_value(eng, h["description"]) == h["value_cents"]  # same value, again
    assert total(eng) == before
    assert entries(eng) == [] and eng.get("/classifications").json() == []


def test_remove_keeps_the_other_entries_and_refuses_one_that_is_not_there(eng):
    h = held(eng)
    other = next(u for u in eng.get("/unclassified").json() if u["symbol"])
    save(eng, h, "VOO")
    assert (
        eng.post("/classify", json={"symbol": other["symbol"], "proxy": "VTI"}).status_code == 200
    )
    r = eng.delete("/classifications", params={"key": "cusip", "value": h["cusip"]})
    assert r.status_code == 200
    assert [e["match"] for e in entries(eng)] == [{"symbol": other["symbol"]}]
    gone = eng.delete("/classifications", params={"key": "cusip", "value": h["cusip"]})
    assert gone.status_code == 400 and "no saved classification" in gone.json()["error"]
    bad = eng.delete("/classifications", params={"key": "isin", "value": "X"})
    assert bad.status_code == 400


def test_an_entry_that_applies_to_nothing_held_is_listed_and_removable(eng):
    assert eng.post("/classify", json={"symbol": "ZZNOTHELD", "proxy": "VOO"}).status_code == 200
    (e,) = eng.get("/classifications").json()
    assert e["value"] == "ZZNOTHELD" and e["description"] is None and e["value_cents"] == 0
    before = total(eng)
    assert (
        eng.delete("/classifications", params={"key": "symbol", "value": "zznotheld "}).status_code
        == 200
    )
    assert eng.get("/classifications").json() == [] and total(eng) == before


def test_a_remove_during_a_run_is_taken_in_its_turn_like_a_save_and_the_run_finishes(tmp_path):
    """Saves and removes are not turned away during a run (3.18: they wait for the run's current
    transaction, no longer). Hold a run, remove an entry in a thread, release, and check both."""
    import threading

    from engine_helpers import Pace, pace_context

    pace = Pace()  # no hold until the second run
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, WFR)
        c.post("/sync")
        wait_done(c)
        c.post("/classify", json={"symbol": "ZZNOTHELD", "proxy": "VOO"})
        pace.hold(3)
        drop(c.paths, FID)
        assert c.post("/sync").json()["started"]
        assert pace.reached.wait(30)
        out = {}
        t = threading.Thread(
            target=lambda: out.update(
                r=c.delete("/classifications", params={"key": "symbol", "value": "ZZNOTHELD"})
            )
        )
        t.start()
        pace.release.set()
        wait_done(c, 120)
        t.join(60)
        assert out["r"].status_code == 200
        assert c.get("/classifications").json() == []
    finally:
        pace.release.set()
        c.app.state.engine.job.join(60)
        c.__exit__(None, None, None)
