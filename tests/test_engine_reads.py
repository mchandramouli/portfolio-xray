"""Read API (task 3.17): each endpoint returns what the query it replaces returned, on the four
samples. In-process engine, offline."""

import json
from datetime import date

import pandas as pd
import pytest

from engine_helpers import FID, WFA, WFR, WSC, Pace, drop, engine_client, pace_context, wait_done
from portfolio_xray.config import load_overrides
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.ui import queries as old  # the page's own queries, until 3.20 removes them

CONTACT = "Test Person person@example.invalid"
ROOT = __import__("pathlib").Path(__file__).parent.parent
PATHS = [
    "/health", "/state", "/inbox", "/exposures", "/filters", "/coverage/accounts",
    "/coverage/lookthrough", "/coverage/unclassified", "/warnings", "/review/counts",
    "/review/accounts", "/review/files", "/review/items", "/unclassified", "/sync",
]  # fmt: skip


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    """An engine that has processed the four samples (with the example 401(k) overrides)."""
    import os

    os.environ["PORTFOLIO_NO_KEYCHAIN"] = "1"
    tmp = tmp_path_factory.mktemp("reads")
    c = engine_client(tmp)
    eng = c.app.state.engine
    eng.ctx.classifier.overrides = load_overrides(ROOT / "config/overrides.401k.example.yaml")
    drop(c.paths, FID, WSC, WFR, WFA)
    c.post("/sync")
    s = wait_done(c)
    assert s["status"] == "done"
    yield c
    c.__exit__(None, None, None)


def frame(payload):
    return pd.DataFrame(payload["rows"], columns=payload["columns"])


def same(a: pd.DataFrame, b: pd.DataFrame):
    cols = list(b.columns)
    key = cols
    x = a[cols].sort_values(key).reset_index(drop=True)
    y = b[cols].sort_values(key).reset_index(drop=True)
    pd.testing.assert_frame_equal(x, y, check_dtype=False)


def conn(c):
    return c.app.state.engine.db.reader()


def test_exposures_match_the_query_they_replace(sample):
    got = frame(sample.get("/exposures").json())
    want = old.load_exposures(conn(sample))
    assert len(got) == len(want) > 1000
    same(got, want)
    assert int(got["value_cents"].sum()) == 1098262803


@pytest.mark.parametrize(
    ("params", "flt"),
    [
        ({"institution": "fidelity"}, old.Filters(institutions=("fidelity",))),
        ({"account_type": "Unknown type"}, old.Filters(account_types=("Unknown type",))),
        ({"account_type": "401k"}, old.Filters(account_types=("401k",))),
        (
            {"institution": ["fidelity", "wealthfront"]},
            old.Filters(institutions=("fidelity", "wealthfront")),
        ),
    ],
)
def test_exposures_keep_their_filters(sample, params, flt):
    got = frame(sample.get("/exposures", params=params).json())
    want = old.load_exposures(conn(sample), flt)
    assert len(got) == len(want)
    same(got, want)


def test_an_account_filter_uses_the_account_key(sample):
    opts = sample.get("/filters").json()
    one = next(o for o in opts if o["institution"] == "wellsfargo")
    got = frame(sample.get("/exposures", params={"account": one["account_key"]}).json())
    want = old.load_exposures(conn(sample), old.Filters(accounts=(one["account_key"],)))
    same(got, want)
    assert set(got["institution"]) == {"wellsfargo"}


def test_filter_choices_match(sample):
    want = old.account_options(conn(sample)).to_dict("records")
    assert sample.get("/filters").json() == want


def test_coverage_endpoints_match(sample):
    c = conn(sample)
    a = pd.DataFrame(sample.get("/coverage/accounts").json())
    same(a, old.account_table(c))
    why = pd.DataFrame(sample.get("/coverage/unclassified").json())
    same(why, old.unclassified_reasons(c))
    lt = pd.DataFrame(sample.get("/coverage/lookthrough").json())
    same(lt, old.lookthrough_coverage(c))


def test_warnings_match(sample):
    stale, mixed = sample.app.state.engine.thresholds()
    assert sample.get("/warnings").json() == old.warnings(conn(sample), date.today(), stale, mixed)


def test_review_reads_match(sample):
    c = conn(sample)
    counts = sample.get("/review/counts").json()
    assert counts["by_kind"] == old.review_count(c) and counts[
        "held_snapshots"
    ] == old.held_snapshots(c)
    assert sample.get("/review/accounts").json() == [dict(r) for r in old.accounts_for_editing(c)]
    assert sample.get("/review/files").json() == [dict(r) for r in old.files_needing_a_name(c)]
    items = sample.get("/review/items").json()
    want = old.open_review_items(c)
    assert [i["item_id"] for i in items] == [r["item_id"] for r in want]
    assert [i["kind"] for i in items] == [r["kind"] for r in want]


def test_unclassified_holdings_match(sample):
    got = pd.DataFrame(sample.get("/unclassified").json())
    want = old.unclassified_holdings(conn(sample))
    same(got, want)
    assert len(got) >= 1  # the example overrides leave the target-date fund


def test_inbox_lists_waiting_files_with_size_and_brokerage_and_no_path(tmp_path):
    c = engine_client(tmp_path)
    try:
        drop(c.paths, FID, WFR)
        (c.paths.inbox / "Stmt_1234567890.csv").write_text("x,y\n1,2\n")
        got = c.get("/inbox").json()
        by = {g["name"]: g for g in got}
        assert by["Portfolio_Positions_Nov-29-2026.csv"]["source_id"] == "fidelity"
        assert by["open-tax-lots-2026-11-29.csv"]["source_id"] == "wealthfront"
        assert by["Stmt_••••••7890.csv"]["source_id"] is None  # digit runs masked
        assert by["open-tax-lots-2026-11-29.csv"]["size_bytes"] == WFR.stat().st_size
        assert str(c.paths.root) not in json.dumps(got)
    finally:
        c.__exit__(None, None, None)


def test_no_response_holds_an_account_number_the_contact_or_a_key(tmp_path, monkeypatch):
    from portfolio_xray import settings

    c = engine_client(tmp_path)
    try:
        settings.save_sec_contact(c.paths, CONTACT)
        settings.save_openfigi_key(c.paths, "abcd-1234-efgh")
        drop(c.paths, FID, WSC, WFR, WFA)
        c.post("/sync")
        wait_done(c)
        from portfolio_xray.sources import detect

        numbers = set()
        for f in (FID, WSC, WFR, WFA):
            for st in detect(f)(f).fetch():
                if (
                    st.account_id and len(st.account_id) > 4
                ):  # a 4-character id is already the label
                    numbers.add(st.account_id)
        assert len(numbers) >= 3
        blob = "\n".join(c.get(p).text for p in PATHS)
        assert len(blob) > 100_000
        for secret in (CONTACT, "example.invalid", "person@", "abcd-1234-efgh"):
            assert secret not in blob, secret
        for n in numbers:
            assert n not in blob, "a clear account number is in a response"
            assert n[:-4] not in blob if len(n) >= 8 else True
    finally:
        c.__exit__(None, None, None)


def test_reads_answer_during_a_slow_sync_and_never_include_a_building_snapshot(tmp_path):
    pace = Pace()
    c = engine_client(tmp_path, make_ctx=pace_context(pace))
    try:
        drop(c.paths, WFR)
        c.post("/sync")
        wait_done(c)
        before = frame(c.get("/exposures").json())
        lines = WFR.read_text().splitlines()
        lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
        (c.paths.inbox / "later.csv").write_text("\n".join(lines))
        pace.count, pace.hold_at = 0, 8
        pace.reached.clear()
        pace.release.clear()
        c.post("/sync")
        assert pace.reached.wait(20)
        import time

        t = time.perf_counter()
        during = frame(c.get("/exposures").json())
        for p in PATHS:
            assert c.get(p).status_code == 200, p
        assert time.perf_counter() - t < 2.0
        assert (
            conn(c).execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[0]
            == 1
        )
        same(during, before)  # the view is still the earlier statement
        assert set(during["statement_date"]) == {"2026-11-27"}
        pace.release.set()
        wait_done(c)
        assert set(frame(c.get("/exposures").json())["statement_date"]) == {"2026-12-04"}
    finally:
        pace.release.set()
        c.__exit__(None, None, None)


def test_an_unready_or_failing_read_gives_a_plain_sentence(tmp_path):
    c = engine_client(tmp_path)
    try:
        eng = c.app.state.engine
        eng.ready = False
        r = c.get("/exposures")
        assert r.status_code == 503 and "starting" in r.json()["error"]
        eng.ready = True
    finally:
        c.__exit__(None, None, None)
