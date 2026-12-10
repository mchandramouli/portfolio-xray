"""Write API (task 3.18): every action, behind an endpoint, and the three review fixes.
In-process engine, offline."""

import json
import re
import time

import pytest

from engine_helpers import (
    FID,
    WFA,
    WFR,
    WSC,
    Pace,
    drop,
    engine_client,
    pace_context,
    wait_done,
)
from portfolio_xray.paths import INBOX_ENV

NONUM = (
    __import__("pathlib").Path(__file__).parent / "fixtures/brokers/generic/no_account_number.csv"
)
CONTACT = "Test Person person@example.invalid"
KEY = "abcd-1234-efgh"
TOTALS = {"wealthfront": 13496502}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("OPENFIGI_API_KEY", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def run_once(c, *files):
    drop(c.paths, *files)
    c.post("/sync")
    return wait_done(c)


def err(r):
    assert r.status_code >= 400, r.text
    return r.json()["error"]


def total(c):
    r = c.app.state.engine.db.reader()
    return r.execute("SELECT COALESCE(SUM(value_cents),0) FROM v_current_exposures").fetchone()[0]


# --- settings: write-only ------------------------------------------------------------------
def test_contact_and_key_are_saved_and_never_returned(eng):
    r = eng.post("/settings/contact", json={"contact": CONTACT})
    assert r.status_code == 200 and r.json() == {"contact_set": True}
    r2 = eng.post("/settings/openfigi-key", json={"key": KEY})
    assert r2.status_code == 200 and KEY not in r2.text
    s = eng.get("/state").json()
    assert s["contact_set"] is True and s["openfigi_key_set"] is True
    blob = r.text + r2.text + eng.get("/state").text
    for secret in (CONTACT, "example.invalid", "person@", KEY):
        assert secret not in blob
    assert eng.delete("/settings/openfigi-key").json() == {"openfigi_key_set": False}
    assert eng.get("/state").json()["openfigi_key_set"] is False


def test_a_bad_contact_or_key_is_refused_without_echoing_it(eng):
    for path, body, bad in (
        ("/settings/contact", {"contact": "ab"}, "ab"),
        ("/settings/openfigi-key", {"key": "bad key!"}, "bad key"),
    ):
        r = eng.post(path, json=body)
        assert r.status_code == 400 and bad not in r.text and "error" in r.json()
    assert eng.post("/settings/contact", json={"contact": CONTACT, "extra": 1}).status_code == 422
    assert eng.post("/settings/contact", json={"contact": CONTACT * 20}).status_code == 422


# --- accounts and review -------------------------------------------------------------------
def test_name_and_type_an_account_and_its_review_item_closes(eng):
    run_once(eng, WFR)
    (a,) = eng.get("/review/accounts").json()
    assert a["account_type"] is None
    assert eng.get("/review/counts").json()["by_kind"]["unknown_account_type"] == 1
    assert (
        eng.post(f"/accounts/{a['account_key']}/type", json={"account_type": "Roth"}).status_code
        == 200
    )
    assert (
        eng.post(f"/accounts/{a['account_key']}/name", json={"name": "  My Roth  "}).status_code
        == 200
    )
    (b,) = eng.get("/review/accounts").json()
    # 3.42: a rename sets the friendly name; the label is the one made at import and stays
    assert (b["account_type"], b["friendly_name"]) == ("Roth", "My Roth")
    assert b["label"] == a["label"] and b["label"] != "My Roth"
    assert "unknown_account_type" not in eng.get("/review/counts").json()["by_kind"]
    assert "Brokerage?" not in err(
        eng.post(f"/accounts/{a['account_key']}/type", json={"account_type": "Brokerage?"})
    )
    assert err(eng.post("/accounts/nonesuch/name", json={"name": "x"}))
    assert err(eng.post("/accounts/nonesuch/type", json={"account_type": "IRA"}))


def held_statement(eng):
    run_once(eng, WFR)
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    short = "\n".join(lines[: len(lines) // 4])
    (eng.paths.inbox / "short.csv").write_text(short)
    eng.post("/sync")
    wait_done(eng)
    (item,) = [i for i in eng.get("/review/items").json() if i["kind"] == "drop_guard"]
    return item["ref"]["snapshot"], short


def test_confirm_makes_the_held_snapshot_current_and_discard_removes_it(eng):
    sid, _ = held_statement(eng)
    assert eng.post(f"/snapshots/{sid}/confirm").status_code == 200
    r = eng.app.state.engine.db.reader()
    assert [x[0] for x in r.execute("SELECT statement_date FROM v_current_snapshots")] == [
        "2026-12-04"
    ]
    assert "no longer held" in err(eng.post(f"/snapshots/{sid}/confirm"))
    assert "no longer held" in err(eng.post(f"/snapshots/{sid}/discard"))


def test_dismiss_an_item(eng):
    run_once(eng, WFR)
    item = eng.app.state.engine.db.repo.add_review_item(
        "failed_file", {"file": "x.csv", "reason": "y"}
    )
    assert eng.post(f"/review/items/{item}/dismiss").status_code == 200
    assert eng.get("/review/items").json() == []
    assert "no longer exists" in err(eng.post("/review/items/99999/dismiss"))


# --- review fix 1: discarding a held statement lets the same file be imported again ---------
def test_discard_a_held_statement_then_drop_the_same_file_again_imports_and_holds_it_again(eng):
    sid, short = held_statement(eng)
    assert eng.post(f"/snapshots/{sid}/discard").status_code == 200
    r = eng.app.state.engine.db.reader()
    assert r.execute("SELECT COUNT(*) FROM snapshots WHERE status='held'").fetchone()[0] == 0
    (eng.paths.inbox / "short-again.csv").write_text(short)  # the same bytes, dropped again
    eng.post("/sync")
    s = wait_done(eng)
    (f,) = s["files"]
    assert f["status"] == "held"  # imported again and held again, not "done, already imported"
    assert f["detail"] != "already imported"
    assert r.execute("SELECT COUNT(*) FROM snapshots WHERE status='held'").fetchone()[0] == 1
    assert len([i for i in eng.get("/review/items").json() if i["kind"] == "drop_guard"]) == 1


def test_a_confirmed_statement_is_still_skipped_when_dropped_again(eng):
    sid, short = held_statement(eng)
    eng.post(f"/snapshots/{sid}/confirm")
    (eng.paths.inbox / "again.csv").write_text(short)
    eng.post("/sync")
    (f,) = wait_done(eng)["files"]
    assert f["status"] == "done" and f["detail"] == "already imported"


# --- review fix 2: naming a file closes its unnamed_account item once imported --------------
def test_naming_a_file_closes_its_unnamed_account_item_once_the_file_is_imported(eng):
    run_once(eng, NONUM)
    assert eng.get("/review/counts").json()["by_kind"]["unnamed_account"] == 1
    (w,) = eng.get("/review/files").json()
    assert (
        eng.post(f"/files/{w['file_hash']}/name", json={"name": "Joint   savings"}).status_code
        == 200
    )
    assert eng.get("/review/files").json()[0]["given"] == "Joint savings"
    assert "unnamed_account" in eng.get("/review/counts").json()["by_kind"]  # not yet imported
    eng.post("/sync")
    assert wait_done(eng)["files"][0]["status"] == "done"
    assert "unnamed_account" not in eng.get("/review/counts").json()["by_kind"]
    assert eng.get("/review/files").json() == []
    assert (
        "Joint savings"
        in eng.app.state.engine.db.reader().execute("SELECT label FROM accounts").fetchone()[0]
    )
    assert err(eng.post("/files/abc/name", json={"name": " "}))


def test_another_files_unnamed_item_is_left_open(eng):
    run_once(eng, NONUM)
    (eng.paths.inbox / "second.csv").write_text("description,market_value\nOther,5.00\n")
    eng.post("/sync")
    wait_done(eng)
    files = eng.get("/review/files").json()
    assert len(files) == 2
    eng.post(f"/files/{files[0]['file_hash']}/name", json={"name": "One"})
    eng.post("/sync")
    wait_done(eng)
    assert eng.get("/review/counts").json()["by_kind"].get("unnamed_account", 0) <= 1


# --- review fix 3: the summary counts only directly held new securities ---------------------
def test_the_first_run_summary_no_longer_reports_thousands_of_new_securities(tmp_path, monkeypatch):
    from portfolio_xray.bundle import DEFAULT_PATH

    monkeypatch.setenv("PORTFOLIO_BUNDLE", str(DEFAULT_PATH))
    c = engine_client(tmp_path)
    try:
        s = run_once(c, FID, WSC, WFR, WFA)
        n = s["summary"]["new_securities"]["count"]
        positions = (
            c.app.state.engine.db.reader().execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        )
        assert positions == 320
        assert 0 < n <= positions, n  # at most one per position; was 8,010
    finally:
        c.app.state.engine.job.join(30)
        c.__exit__(None, None, None)


# --- classify, backup, rebuild --------------------------------------------------------------
def test_classify_saves_an_entry_and_reclassifies_at_once(eng):
    run_once(eng, FID)
    (before,) = [u for u in eng.get("/unclassified").json() if u["symbol"] is None][:1]
    r = eng.post(
        "/classify",
        json={"description": before["description"], "proxy": "VOO", "status": "estimate"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["saved"] == before["description"] and body["snapshots"] >= 1
    after = {u["description"] for u in eng.get("/unclassified").json()}
    assert (before["description"] in after) == body["still_unclassified"]
    assert eng.paths.overrides_file.exists()
    assert before["description"].upper() in eng.paths.overrides_file.read_text().upper()


def test_classify_refuses_a_bad_request_with_a_plain_sentence(eng):
    run_once(eng, FID)
    assert "proxy ticker" in err(eng.post("/classify", json={"description": "X"}))
    assert "proxy ticker" in err(
        eng.post(
            "/classify",
            json={"description": "X", "proxy": "VOO", "rows": [{"asset_class": "Cash"}]},
        )
    )
    assert "which holding" in err(eng.post("/classify", json={"proxy": "VOO"}))
    assert "status" in err(
        eng.post("/classify", json={"description": "X", "proxy": "VOO", "status": "maybe"})
    )
    assert "Not saved" in err(
        eng.post("/classify", json={"description": "X", "rows": [{"asset_class": "Nonsense"}]})
    )


def test_backup_and_rebuild(eng):
    run_once(eng, WFR)
    name = eng.post("/backup").json()["name"]
    assert (eng.paths.backups / name).exists()
    r = eng.post("/rebuild").json()
    assert r["snapshots"] == 1 and total(eng) == TOTALS["wealthfront"]


# --- the exit check: saves while a slow sync runs ------------------------------------------
def test_twenty_saves_during_a_slow_run_each_succeed_within_two_seconds_and_totals_stay_right(
    tmp_path,
):
    pace = Pace(delay=0.002)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, FID, WSC, WFR, WFA)
        c.post("/sync")
        # wait until the run is inside a file, then save an account type every 30 ms
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not c.get("/review/accounts").json():
            time.sleep(0.01)
        accounts = c.get("/review/accounts").json()
        assert accounts, "no account to save to yet"
        durations, types = [], ["taxable", "IRA", "Roth", "401k", "HSA"]
        still_running = 0
        for i in range(20):
            key = accounts[i % len(accounts)]["account_key"]
            if c.get("/sync").json()["status"] == "running":
                still_running += 1
            t = time.perf_counter()
            r = c.post(f"/accounts/{key}/type", json={"account_type": types[i % 5]})
            durations.append(time.perf_counter() - t)
            assert r.status_code == 200, r.text
            time.sleep(0.03)
        s = wait_done(c)
        assert s["status"] == "done"
        assert max(durations) < 2.0, durations
        assert still_running >= 5, "the run ended before the saves did; they did not overlap it"
        assert sum(a["total_cents"] for a in s["summary"]["accounts"]) == 1098262803
        assert total(c) == 1098262803
        r = c.app.state.engine.db.reader()
        assert r.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert r.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        c.app.state.engine.job.join(30)
        c.__exit__(None, None, None)


def test_a_save_made_while_a_file_is_held_waits_for_its_transaction_and_then_succeeds(tmp_path):
    pace = Pace(hold_at=4)
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, WFR)
        eng = c.app.state.engine
        with eng.db.write() as repo:  # an account to save to
            repo.conn.execute(
                "INSERT INTO accounts (account_key, institution, label, authoritative_source) "
                "VALUES ('k1','x','X','x')"
            )
        c.post("/sync")
        assert pace.reached.wait(20)
        import threading

        out = {}

        def save():
            t = time.perf_counter()
            out["r"] = c.post("/accounts/k1/type", json={"account_type": "IRA"})
            out["t"] = time.perf_counter() - t

        th = threading.Thread(target=save)
        th.start()
        time.sleep(0.3)
        assert th.is_alive()  # the run holds the write lock; the save waits its turn
        pace.release.set()
        th.join(15)
        assert out["r"].status_code == 200 and out["t"] < 5
        wait_done(c)
    finally:
        pace.release.set()
        c.app.state.engine.job.join(30)
        c.__exit__(None, None, None)


def test_no_write_response_holds_a_secret(eng):
    run_once(eng, WFR)
    texts = [
        eng.post("/settings/contact", json={"contact": CONTACT}).text,
        eng.post("/settings/openfigi-key", json={"key": KEY}).text,
        eng.post("/backup").text,
        eng.post("/rebuild").text,
    ]
    blob = "\n".join(texts)
    for secret in (CONTACT, "example.invalid", KEY):
        assert secret not in blob
    assert not re.search(r"Traceback|File \"", blob)
    _ = json


# --- 3.42: the friendly name -------------------------------------------------------------------
def names_everywhere(eng) -> dict:
    """What each place that shows an account calls it (all from the engine's answers)."""
    return {
        "filters": [f["label"] for f in eng.get("/filters").json()],
        "coverage": [r["account"] for r in eng.get("/coverage/accounts").json()],
        "listing": [r["shown_name"] for r in eng.get("/accounts").json()],
    }


def test_a_friendly_name_is_shown_everywhere_and_the_label_stays(eng):
    run_once(eng, WFR)
    (a,) = eng.get("/review/accounts").json()
    key, label = a["account_key"], a["label"]
    assert a["friendly_name"] is None
    assert set(map(tuple, names_everywhere(eng).values())) == {(label,)}  # no name: the label
    assert eng.post(f"/accounts/{key}/name", json={"name": "  Kid   savings "}).status_code == 200
    (b,) = eng.get("/review/accounts").json()
    assert (b["label"], b["friendly_name"]) == (label, "Kid savings")
    assert set(map(tuple, names_everywhere(eng).values())) == {("Kid savings",)}
    (row,) = eng.get("/accounts").json()
    assert (row["label"], row["friendly_name"], row["shown_name"]) == (
        label,
        "Kid savings",
        "Kid savings",
    )
    # an empty name clears it, and the label is shown again
    assert eng.post(f"/accounts/{key}/name", json={"name": "   "}).status_code == 200
    (c,) = eng.get("/review/accounts").json()
    assert (c["label"], c["friendly_name"]) == (label, None)
    assert set(map(tuple, names_everywhere(eng).values())) == {(label,)}


def test_a_reimport_of_the_same_statement_keeps_the_friendly_name(eng):
    run_once(eng, WFR)
    (a,) = eng.get("/review/accounts").json()
    eng.post(f"/accounts/{a['account_key']}/name", json={"name": "Kid savings"})
    (eng.paths.inbox / "again.csv").write_text(WFR.read_text())  # the same statement, a new file
    eng.post("/sync")
    wait_done(eng)
    (b,) = eng.get("/review/accounts").json()
    assert (b["account_key"], b["label"], b["friendly_name"]) == (
        a["account_key"], a["label"], "Kid savings",
    )  # fmt: skip
    assert names_everywhere(eng)["coverage"] == ["Kid savings"]


# --- 3.42b: the rows of Account settings do not move --------------------------------------------
def test_review_accounts_are_ordered_by_label_whatever_the_type_or_the_friendly_name(eng):
    run_once(eng, WFR, FID)
    first = eng.get("/review/accounts").json()
    assert len(first) == 2
    by_label = sorted(first, key=lambda a: a["label"])
    assert [a["label"] for a in first] == [a["label"] for a in by_label]
    a, b = by_label
    eng.post(f"/accounts/{a['account_key']}/type", json={"account_type": "Roth"})  # the first
    assert [x["label"] for x in eng.get("/review/accounts").json()] == [a["label"], b["label"]]
    eng.post(f"/accounts/{a['account_key']}/name", json={"name": "Zzz"})
    eng.post(f"/accounts/{b['account_key']}/name", json={"name": "Aaa"})
    eng.post(f"/accounts/{b['account_key']}/type", json={"account_type": "IRA"})
    assert [x["label"] for x in eng.get("/review/accounts").json()] == [a["label"], b["label"]]
