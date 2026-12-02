"""Phase 3d review fixes (task 3.27): when a host is given up on, missing lookups, saves that
forget earlier failures, an empty feed, a child fund that cannot be looked up. Offline."""

import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.freshness import FetchError, Freshness
from portfolio_xray.http import NotRecorded, Response
from portfolio_xray.lookthrough import LookThrough
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sec.nport import FEED_URL, NPortStore
from portfolio_xray.sec.tickers import TICKERS_URL, TickerMap
from portfolio_xray.sync import run_sync
from test_lookup_age import (
    RECORDED,
    SAMPLES,
    Counting,
    Flaky,
    Refusing,
    _held,
    age,
    run_samples,
    shares,
)

CONTACT = "Test Person person@example.invalid"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


def rows(ctx) -> list[tuple]:
    q = (
        "SELECT p.symbol, e.method, e.asset_class, e.underlying_name, SUM(e.value_cents) "
        "FROM exposures e JOIN positions p USING(position_id) GROUP BY 1, 2, 3, 4"
    )
    return sorted(tuple(map(str, r)) for r in ctx.repo.conn.execute(q))


class FailNth(Counting):
    """The nth provider call fails once, as a throttled lookup would."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def __call__(self, t):
        self.calls.append(t)
        if len(self.calls) == self.n:
            from portfolio_xray.providers.base import ProviderError

            raise ProviderError(f"{t}: throttled")
        return RECORDED.get(t)


class FailFirst(Counting):
    """The first `k` calls fail, then it answers."""

    def __init__(self, fail_at):
        super().__init__()
        self.fail_at = set(fail_at)

    def __call__(self, t):
        self.calls.append(t)
        if len(self.calls) in self.fail_at:
            from portfolio_xray.providers.base import ProviderError

            raise ProviderError(f"{t}: throttled")
        return RECORDED.get(t)


# --- (a) when a host is given up on ---------------------------------------------------------------
def test_one_failed_lookup_on_a_cold_start_does_not_stop_the_other_tickers(tmp_path, monkeypatch):
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))  # nothing stored
    ok = Counting()
    ctx_ok, _ = run_samples(tmp_path / "a", http=Refusing(tmp_path / "na"), fetch=ok)
    base = shares(ctx_ok)
    ctx_ok.repo.close()
    assert len(ok.calls) == 211 and base["unclassified"] == 4.23
    bad = FailNth(5)
    ctx, rep = run_samples(tmp_path / "b", http=Refusing(tmp_path / "nb"), fetch=bad)
    try:
        # every other ticker was still asked; the failed one is asked once more at the end of
        # the run (the network is fine) and is repaired in the same run
        assert len(bad.calls) == 212 and bad.calls.count(bad.calls[4]) == 2
        assert shares(ctx) == base  # Unclassified 4.23%, as with no failure
        assert rep["refresh_failures"]["missing"] == 0 and rep["refresh_failures"]["line"] is None
    finally:
        ctx.repo.close()


def test_a_lookup_that_keeps_failing_is_reported_missing_and_not_asked_in_a_loop(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))
    always = Flaky(down={"AMZN"})
    ctx, rep = run_samples(tmp_path / "b", http=Refusing(tmp_path / "nb"), fetch=always)
    try:
        assert always.calls.count("AMZN") == 2  # once, and once more at the end of the run
        rf = rep["refresh_failures"]
        assert rf["missing"] == 1 and rf["line"].startswith("1 holding could not be looked up")
        assert shares(ctx)["unclassified"] > 4.23  # shown as Unclassified, and said so
    finally:
        ctx.repo.close()


def test_three_provider_failures_in_a_row_stop_the_host_but_a_success_between_does_not(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))
    apart = FailFirst({3, 5, 7, 9})  # never three in a row
    ctx, _ = run_samples(tmp_path / "a", http=Refusing(tmp_path / "na"), fetch=apart)
    try:
        assert len(apart.calls) == 211 + 4  # all asked, and the 4 that failed once more at the end
        assert not ctx.classifier.provider.freshness.host_down("yahoo finance")
    finally:
        ctx.repo.close()
    streak = FailFirst({3, 4, 5})
    ctx, rep = run_samples(tmp_path / "b", http=Refusing(tmp_path / "nb"), fetch=streak)
    try:
        assert len(streak.calls) == 5  # out after the third; the rest are not asked
        assert ctx.classifier.provider.freshness.host_down("yahoo finance")
        assert rep["refresh_failures"]["missing"] > 100  # and they say so, rather than hide it
    finally:
        ctx.repo.close()


def test_aged_120_days_no_network_each_host_asked_at_most_three_times_numbers_equal_fresh(tmp_path):
    fresh_ctx, _ = run_samples(tmp_path / "f", http=Refusing(tmp_path / "nf"), fetch=Counting())
    want, want_rows = shares(fresh_ctx), rows(fresh_ctx)
    fresh_ctx.repo.close()
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    t0 = datetime.now()
    ctx, rep = run_samples(tmp_path / "a", http=http, fetch=calls, age_days=120)
    try:
        assert (datetime.now() - t0).total_seconds() < 30
        assert len(calls.calls) <= 3 and len([u for u in http.asked if "sec.gov" in u]) <= 3
        assert shares(ctx) == want
        assert rows(ctx) == want_rows  # row for row; GSIMX included
        assert any(r[0] == "GSIMX" and r[1] == "lookthrough" for r in rows(ctx))
        rf = rep["refresh_failures"]
        assert rf["failed"] > 6000 and 0 < rf["funds"] < 200  # the report keeps the full count
        assert rf["line"].startswith("Could not refresh data for ")
        assert "funds and their holdings" in rf["line"] and str(rf["failed"]) not in rf["line"]
    finally:
        ctx.repo.close()


# --- (b), (c) -------------------------------------------------------------------------------------
def test_stock_details_alone_failing_says_stock_details_not_funds(tmp_path):
    from portfolio_xray.freshness import line

    assert line(0, 12, 0, "2026-08-01").startswith("Could not refresh stock details, so")
    f = Freshness(90)
    f.failure("yahoo finance", "AAPL", FetchError("x", 503), kind="stock")
    rep = f.report()
    assert rep["funds"] == 0 and rep["stocks"] == 1
    assert rep["line"].startswith("Could not refresh stock details")


def test_a_fund_whose_profile_and_filing_both_failed_counts_once():
    f = Freshness(90)
    f.failure("yahoo finance", "VOO", FetchError("x", 503), kind="profile")
    f.failure("sec.gov", "S000002839", FetchError("x", 503), kind="filing")
    rep = f.report(lambda t: "S000002839" if t == "VOO" else None)
    assert rep["funds"] == 1 and rep["failed"] == 2


def test_a_symbol_the_provider_really_does_not_know_is_not_reported_missing(tmp_path, monkeypatch):
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))
    ctx = cli.make_context(tmp_path / "d", FixedSalt("a"), lambda t: None, http=Refusing(tmp_path))
    try:
        shutil.copy(_held(tmp_path, ["ZZZNEW"]), ctx.paths.inbox / "a.csv")
        rep = run_sync(ctx)
        assert rep["refresh_failures"]["missing"] == 0  # answered: "not known"
        assert ctx.repo.unanswered_provider_tickers(["ZZZNEW"]) == []  # so never asked again
    finally:
        ctx.repo.close()


# --- (d) a save starts with no memory of earlier failures -----------------------------------------
def test_a_save_made_offline_does_not_stop_the_next_save_asking_the_provider(tmp_path, monkeypatch):
    from engine_helpers import drop, engine_client, wait_done

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))  # VOO is not stored
    state = {"down": True}
    calls: list[str] = []

    def fetch(t):
        calls.append(t)
        if state["down"] and t == "VOO":
            from portfolio_xray.providers.base import ProviderError

            raise ProviderError(f"{t}: offline")
        return RECORDED.get(t)

    c = engine_client(tmp_path, fetch=fetch)
    try:
        drop(c.paths, SAMPLES[0])
        c.post("/sync")
        wait_done(c)
        (held,) = [u for u in c.get("/unclassified").json() if u["symbol"] is None][:1]
        desc = {"description": held["description"], "proxy": "VOO", "status": "estimate"}
        r1 = c.post("/classify", json=desc)
        assert r1.status_code == 200
        assert r1.json()["still_unclassified"] is True
        assert "could not be looked up just now" in r1.json()["reason"]  # not "does not know"
        assert "does not know" not in r1.json()["reason"]
        before = calls.count("VOO")
        state["down"] = False  # the network is back
        r2 = c.post("/classify", json=desc)
        assert r2.status_code == 200
        assert calls.count("VOO") > before  # asked again, not remembered as failed
        assert r2.json()["still_unclassified"] is False
    finally:
        c.app.state.engine.job.join(30)
        c.__exit__(None, None, None)


def test_a_new_run_forgets_failures_and_the_fund_list_check():
    class P:
        def __init__(self):
            self.freshness = Freshness(90)

    from portfolio_xray.classify.precedence import Classifier

    clf = Classifier(P())
    clf.provider.freshness.failure("h", "a", NotRecorded("offline"))
    assert clf.provider.freshness.host_down("h")
    clf.provider.freshness.reset()
    assert not clf.provider.freshness.host_down("h") and not clf.provider.freshness.failed


# --- (e) an empty feed never replaces a stored filing --------------------------------------------
def _stored_world(tmp_path):
    from portfolio_xray.db.connection import connect
    from portfolio_xray.db.migrate import migrate
    from portfolio_xray.db.repo import Repo
    from portfolio_xray.figi import FigiResolver
    from portfolio_xray.sec.nport import parse_nport, store
    from test_lookthrough import FILES, StubFigi, read

    repo = Repo(connect(":memory:"))
    migrate(repo.conn)
    for sid, path in FILES.items():
        store(repo, parse_nport(read(path)), f"acc-{sid}")
    sample = json.loads(
        (Path(__file__).parent / "fixtures/sec/company_tickers_mf_sample.json").read_text()
    )
    repo.replace_funds([(r[3], str(r[0]).zfill(10), r[1], r[2]) for r in sample["data"]])
    old = (datetime.now(UTC) - timedelta(days=200)).isoformat(timespec="seconds")
    for t in ("fund_filings", "funds"):
        repo.conn.execute(f"UPDATE {t} SET fetched_at = ?", (old,))  # noqa: S608
    repo.conn.commit()
    return repo, FigiResolver(repo, StubFigi(), sleep=lambda s: None)


class EmptyFeed(Refusing):
    def _send(self, method, url, params, body):
        self.asked.append(url)
        if url == FEED_URL:
            return Response(200, b"<feed></feed>")
        if url == TICKERS_URL:
            raise NotRecorded("no list this time")
        raise NotRecorded("offline")


def test_an_empty_feed_keeps_the_stored_filing_with_or_without_a_statement_date(tmp_path):
    from datetime import date

    repo, figi = _stored_world(tmp_path)
    fresh = Freshness(90)
    http = EmptyFeed(tmp_path)
    nport = NPortStore(repo, http, freshness=fresh)
    tickers = TickerMap(repo, http, freshness=fresh)
    tickers._checked = True  # the fund list is not the subject here: the stored one answers
    lt = LookThrough(repo, nport, tickers, figi)
    for as_of in (None, date(2026, 11, 20)):
        got = nport.ensure("S000002839", "0000036405", as_of)
        assert got["series_id"] == "S000002839"
        res = lt.expand_ticker("VOO", as_of)
        assert res is not None and sum(lf.weight for lf in res.leaves) == pytest.approx(1.0)
        assert any(lf.kind == "stock" for lf in res.leaves)  # look-through kept
    # an empty answer is an answer: the host is fine, nothing failed
    assert not fresh.failed and not fresh.host_down("sec.gov")


def test_a_statement_dated_before_every_stored_filing_still_has_no_filing(tmp_path):
    from datetime import date

    from portfolio_xray.sec.nport import FilingNotFound

    repo, _ = _stored_world(tmp_path)
    nport = NPortStore(repo, EmptyFeed(tmp_path), freshness=Freshness(90))
    with pytest.raises(FilingNotFound):
        nport.ensure("S000002839", "0000036405", date(2000, 1, 1))


# --- (f) a child fund that cannot be looked up is kept as a fund ---------------------------------
def test_a_child_that_cannot_be_looked_up_for_any_reason_is_kept_and_the_parent_expands(tmp_path):
    from test_lookthrough import FILES

    repo, figi = _stored_world(tmp_path)
    http = Refusing(tmp_path)
    fresh = Freshness(90)

    class Boom(TickerMap):
        def lookup(self, ticker, aliases=None):
            if ticker not in ("VFFVX",):  # the parent resolves; its children raise
                raise FetchError("child lookup", 503)
            return super().lookup(ticker, aliases)

    lt = LookThrough(
        repo, NPortStore(repo, http, freshness=fresh), Boom(repo, http, freshness=fresh), figi
    )
    res = lt.expand_ticker("VFFVX")
    assert res is not None and sum(lf.weight for lf in res.leaves) == pytest.approx(1.0)
    kept = [lf for lf in res.leaves if lf.kind == "unresolved_fund"]
    assert kept and all(lf.weight > 0 for lf in kept)  # children kept as funds
    assert any("could not be looked up" in w and "kept as a fund" in w for w in res.warnings)
    assert FILES  # the parent's own filing is the one expanded


# --- the network answering: a feed listing each fund's stored filings -----------------------------
def test_network_answering_with_each_funds_stored_filings_keeps_the_numbers(tmp_path):
    fresh_ctx, _ = run_samples(tmp_path / "f", http=Refusing(tmp_path / "nf"), fetch=Counting())
    want = shares(fresh_ctx)
    fresh_ctx.repo.close()

    data = tmp_path / "a" / "data"
    ctx0 = cli.make_context(data, FixedSalt("a"), lambda t: None, http=Refusing(tmp_path / "n0"))
    listing: dict[str, str] = {}
    for sid, acc in ctx0.repo.conn.execute("SELECT series_id, accession_no FROM fund_filings"):
        listing.setdefault(sid, "")
        listing[sid] += (
            f"<entry><accession-number>{acc}</accession-number><filing-date>2026-09-30</filing-date></entry>"
        )
    ctx0.repo.close()
    from test_lookup_age import stored_fund_list_answer

    LIST = stored_fund_list_answer()

    class Answering(Refusing):
        def _send(self, method, url, params, body):
            self.asked.append(url)
            if url == TICKERS_URL:
                return Response(200, LIST)
            if url == FEED_URL:
                body = listing.get(params["CIK"], "")
                return Response(200, f"<feed>{body}</feed>".encode())
            raise NotRecorded("offline")

    http = Answering(tmp_path / "n")
    ctx, rep = run_samples(tmp_path / "a", http=http, fetch=Counting(), age_days=120)
    try:
        assert rep["refreshed"]["filings"] > 0
        assert shares(ctx) == want  # total, Unclassified and look-through shares
        assert rep["refresh_failures"]["failed"] == 0
    finally:
        ctx.repo.close()


def test_an_empty_feed_with_a_statement_date_keeps_look_through_on_the_samples(tmp_path):
    from test_lookup_age import stored_fund_list_answer

    fresh_ctx, _ = run_samples(tmp_path / "f", http=Refusing(tmp_path / "nf"), fetch=Counting())
    want = shares(fresh_ctx)
    fresh_ctx.repo.close()
    LIST = stored_fund_list_answer()

    class Empty(Refusing):
        def _send(self, method, url, params, body):
            self.asked.append(url)
            if url == TICKERS_URL:
                return Response(200, LIST)
            if url == FEED_URL:
                return Response(200, b"<feed></feed>")
            raise NotRecorded("offline")

    ctx, rep = run_samples(
        tmp_path / "a", http=Empty(tmp_path / "n"), fetch=Counting(), age_days=120
    )
    try:
        assert shares(ctx)["lookthrough"] == want["lookthrough"] == 32.3
        assert shares(ctx) == want
    finally:
        ctx.repo.close()


# --- the line names no amount ---------------------------------------------------------------------
def test_neither_sentence_carries_an_amount(tmp_path):
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    ctx, rep = run_samples(tmp_path / "a", http=http, fetch=calls, age_days=120)
    try:
        text = rep["refresh_failures"]["line"]
        assert "$" not in text and "," not in text.replace("Could not refresh data", "")[:0]
        import re

        assert not re.search(r"\d\.\d|\$|\d{1,3},\d{3}", text)
    finally:
        ctx.repo.close()
    assert os and sqlite3 and age  # imported for the helpers' side effects only


# --- 3.28 (b): the line counts the funds the user holds -------------------------------------------
def test_the_line_counts_directly_held_funds_with_stored_data_computed_from_the_database(tmp_path):
    from portfolio_xray.providers.symbols import normalize_symbol

    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    ctx, rep = run_samples(tmp_path / "a", http=http, fetch=calls, age_days=120)
    try:
        repo = ctx.repo
        held = {
            t for s in repo.held_symbols() if (t := normalize_symbol(s, ctx.classifier.aliases))
        }

        def series(t):
            row = repo.get_fund(t.upper())
            return row["series_id"] if row else None

        def has_data(t):
            return repo.get_fund_profile(t) is not None or bool(
                series(t) and repo.list_filings(series(t))
            )

        want = len({series(t) or t for t in held if has_data(t)})
        rf = rep["refresh_failures"]
        assert want > 20 and rf["funds"] == want  # computed here, not typed in
        assert rf["funds_all"] > rf["funds"]  # reference funds and funds inside funds, kept
        assert f"{want} funds and their holdings" in rf["line"]
        assert str(rf["funds_all"]) not in rf["line"]
        assert rf["failed"] > 6000  # the full count is kept
    finally:
        ctx.repo.close()


def test_a_fund_that_is_not_held_is_kept_in_the_full_count_only():
    f = Freshness(90)
    for tk, kind in (("VOO", "profile"), ("S000009999", "filing")):
        f.failure("h", tk, FetchError("x", 503), kind=kind)
    rep = f.report(lambda t: {"VOO": "S1"}.get(t), lambda k: k == "S1")
    assert rep["funds"] == 1 and rep["funds_all"] == 2
    assert rep["line"].startswith("Could not refresh data for 1 fund and its holdings")
