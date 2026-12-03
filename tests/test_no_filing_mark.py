"""Task 3.29: SEC's answer "this fund has no filing" is remembered for `lookup_max_age_days`.
Offline: SEC is a stub that answers, answers an error, or refuses."""

from datetime import UTC, datetime, timedelta

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.http import NotRecorded, Response
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sec.nport import ARCHIVE, FEED_URL
from portfolio_xray.sync import run_sync
from test_lookup_age import SAMPLES, Counting, Refusing, run_samples

CONTACT = "Test Person person@example.invalid"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


class Sec(Refusing):
    """The feed answers `listing` (series -> accession list) or an error; counts feed requests."""

    def __init__(self, tmp, mode="empty", listing=None, xml=None):
        super().__init__(tmp)
        self.mode, self.listing, self.xml = mode, listing or {}, xml or {}
        self.feeds: list[str] = []

    def _send(self, method, url, params, body):
        self.asked.append(url)
        if url == FEED_URL:
            self.feeds.append(params["CIK"])
            if self.mode == "refuse":
                raise NotRecorded("offline")
            if self.mode == "503":
                return Response(503, b"busy")
            entries = "".join(
                f"<entry><accession-number>{a}</accession-number>"
                "<filing-date>2026-10-30</filing-date></entry>"
                for a in self.listing.get(params["CIK"], [])
            )
            return Response(200, f"<feed>{entries}</feed>".encode())
        for (cik, acc), xml in self.xml.items():
            if url == ARCHIVE.format(cik=str(int(cik)), acc=acc.replace("-", "")):
                return Response(200, xml)
        if "openfigi" in url:
            return Response(
                200,
                (
                    "[" + ",".join(['{"warning": "No identifier found."}'] * len(body)) + "]"
                ).encode(),
            )
        raise NotRecorded("offline")


VOO_SERIES = "S000002839"


def samples(tmp, **kw):
    """The four samples on the shipped bundle, with VOO's stored filings deleted first. Since 3.30
    the five held funds the classifier keeps whole are never asked for, so the fund that has a
    series and no filing, and is looked through, is VOO."""
    ctx0 = cli.make_context(tmp / "data", FixedSalt("a"), lambda t: None, http=Refusing(tmp / "s"))
    c = ctx0.repo.conn
    ids = "SELECT filing_id FROM fund_filings WHERE series_id = ?"
    c.execute(f"DELETE FROM fund_holdings WHERE filing_id IN ({ids})", (VOO_SERIES,))  # noqa: S608
    c.execute("DELETE FROM fund_filings WHERE series_id = ?", (VOO_SERIES,))
    c.commit()
    ctx0.repo.close()
    return run_samples(tmp, **kw)


def two_runs(tmp_path, http1, http2, **kw):
    """Run 1: the four samples. Run 2: the same data folder, an empty inbox."""
    ctx, rep1 = samples(tmp_path, http=http1, fetch=Counting(), **kw)
    ctx.repo.close()
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=http2)
    return ctx2, rep1


def test_run_two_with_an_empty_inbox_asks_sec_for_no_fund_that_has_no_filing(tmp_path):
    h1, h2 = Sec(tmp_path / "n1"), Sec(tmp_path / "n2")
    ctx2, _ = two_runs(tmp_path, h1, h2)
    try:
        assert len(h1.feeds) > 0  # run 1 asks (the funds held that have a series, no filing)
        run_sync(ctx2)
        assert h2.feeds == []  # run 2: remembered, so no request
    finally:
        ctx2.repo.close()


def marks(ctx):
    return {
        r[0]: r[1]
        for r in ctx.repo.conn.execute("SELECT series_id, checked_at FROM fund_no_filing")
    }


def age_marks(data, days):
    import sqlite3

    c = sqlite3.connect(data / "portfolio.db")
    then = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    c.execute("UPDATE fund_no_filing SET checked_at = ?", (then,))
    c.commit()
    c.close()


def test_a_new_statement_for_an_existing_account_asks_for_no_marked_series(tmp_path):
    h1, h2 = Sec(tmp_path / "n1"), Sec(tmp_path / "n2")
    ctx2, _ = two_runs(tmp_path, h1, h2)
    try:
        marked = set(marks(ctx2))
        assert marked
        text = (
            SAMPLES[2]
            .read_text()
            .replace("2026-11-29", "2026-12-05")
            .replace("11/27/2026", "12/04/2026")
        )
        (ctx2.paths.inbox / "later.csv").write_text(text)
        run_sync(ctx2)
        assert not (set(h2.feeds) & marked)
    finally:
        ctx2.repo.close()


def test_marks_aged_120_days_are_asked_once_each_and_restamped(tmp_path):
    h1 = Sec(tmp_path / "n1")
    ctx, _ = samples(tmp_path, http=h1, fetch=Counting())
    before = set(marks(ctx))
    ctx.repo.close()
    age_marks(tmp_path / "data", 120)
    h2 = Sec(tmp_path / "n2")
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=h2)
    try:
        run_sync(ctx2)
        asked = [s for s in h2.feeds if s in before]
        # the held funds are asked, once each. The money-market child inside GSIMX is only
        # asked during a look-through, which an empty inbox does not do: it stays aged.
        assert asked and len(asked) == len(set(asked)) and set(h2.feeds) <= before
        cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        now_marks = marks(ctx2)
        assert set(now_marks) == before
        assert {s for s, v in now_marks.items() if v > cutoff} == set(asked)  # restamped
    finally:
        ctx2.repo.close()


def test_a_shorter_limit_forces_a_recheck_of_a_two_day_old_mark(tmp_path):
    ctx, _ = samples(tmp_path, http=Sec(tmp_path / "n1"), fetch=Counting())
    before = set(marks(ctx))
    ctx.repo.close()
    age_marks(tmp_path / "data", 2)
    for limit, expect_asked in ((90, False), (1, True)):
        (tmp_path / "data" / "config").mkdir(parents=True, exist_ok=True)
        (tmp_path / "data" / "config" / "config.yaml").write_text(f"lookup_max_age_days: {limit}\n")
        h = Sec(tmp_path / f"n{limit}")
        c = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=h)
        try:
            run_sync(c)
            assert bool(set(h.feeds) & before) is expect_asked
        finally:
            c.repo.close()
        age_marks(tmp_path / "data", 2)  # the 1-day run restamped them


@pytest.mark.parametrize("mode", ["refuse", "503"])
def test_a_failed_request_stamps_nothing_and_the_next_run_asks(tmp_path, mode):
    ctx, _ = samples(tmp_path, http=Sec(tmp_path / "n1", mode), fetch=Counting())
    try:
        assert marks(ctx) == {}
    finally:
        ctx.repo.close()
    h2 = Sec(tmp_path / "n2")
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=h2)
    try:
        run_sync(ctx2)
        assert h2.feeds  # asked again
        assert marks(ctx2)  # and now remembered
    finally:
        ctx2.repo.close()


def test_an_expired_mark_whose_feed_now_lists_a_filing_stores_it_and_clears_the_mark(tmp_path):
    from pathlib import Path

    voo = Path(__file__).parent / "fixtures/nport/VOO_S000002839_2026-09-30.xml"
    ctx, _ = samples(tmp_path, http=Sec(tmp_path / "n1"), fetch=Counting())
    ctx.repo.close()
    import sqlite3

    c = sqlite3.connect(tmp_path / "data" / "portfolio.db")
    # a held fund with a series and no stored filing: pretend the voo filing is its feed answer
    (series, cik, tk) = c.execute(
        "SELECT series_id, cik, fund_ticker FROM funds WHERE series_id = ? AND fund_ticker = 'VOO'",
        (VOO_SERIES,),
    ).fetchone()
    assert series in {r[0] for r in c.execute("SELECT series_id FROM fund_no_filing")}
    c.close()
    age_marks(tmp_path / "data", 120)
    acc = "0000000000-26-000001"
    xml = voo.read_bytes().replace(b"S000002839", series.encode())
    h2 = Sec(tmp_path / "n2", listing={series: [acc]}, xml={(cik, acc): xml})
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=h2)
    try:
        rep = run_sync(ctx2)
        assert ctx2.repo.list_filings(series)  # stored
        assert series not in marks(ctx2)  # mark deleted
        assert (
            rep["refresh_failures"]["line"] is None
            or "could not be" in rep["refresh_failures"]["line"]
        )
        assert tk
    finally:
        ctx2.repo.close()


def test_storing_a_filing_by_any_route_deletes_the_mark(tmp_path):
    from portfolio_xray.db.connection import connect
    from portfolio_xray.db.migrate import migrate
    from portfolio_xray.db.repo import Repo

    repo = Repo(connect(":memory:"))
    migrate(repo.conn)
    repo.mark_no_filing("S1")
    assert repo.no_filing_mark("S1")
    repo.insert_filing("S1", "2026-09-30", "acc-1", 0.0)
    assert repo.no_filing_mark("S1") is None


def test_the_mark_is_not_a_bundle_table_and_a_new_database_still_seeds(tmp_path):
    from portfolio_xray.db.repo import Repo

    assert "fund_no_filing" not in Repo.BUNDLE_TABLES
    ctx = cli.make_context(tmp_path / "d", FixedSalt("a"), lambda t: None, http=Refusing(tmp_path))
    try:
        n = ctx.repo.conn.execute("SELECT COUNT(*) FROM fund_filings").fetchone()[0]
        assert n > 50  # seeded from the bundle
        assert ctx.repo.conn.execute("SELECT COUNT(*) FROM fund_no_filing").fetchone()[0] == 0
        assert not ctx.repo.is_empty_of_lookups()
    finally:
        ctx.repo.close()


def test_a_statement_dated_before_every_stored_filing_is_marked_but_later_ones_still_use_it(
    tmp_path,
):
    from datetime import date

    from portfolio_xray.db.connection import connect
    from portfolio_xray.db.migrate import migrate
    from portfolio_xray.db.repo import Repo
    from portfolio_xray.freshness import Freshness
    from portfolio_xray.sec.nport import FilingNotFound, NPortStore

    repo = Repo(connect(":memory:"))
    migrate(repo.conn)
    repo.insert_filing("S1", "2026-09-30", "acc-1", 0.0)
    repo.conn.commit()
    http = Sec(tmp_path)
    store = NPortStore(repo, http, freshness=Freshness(90))
    with pytest.raises(FilingNotFound):
        store.ensure("S1", "0000000001", date(2000, 1, 1))
    assert repo.no_filing_mark("S1") and len(http.feeds) == 1  # marked
    store2 = NPortStore(repo, http, freshness=Freshness(90))  # the next run
    assert store2.ensure("S1", "0000000001", date(2026, 11, 1))["period_date"] == "2026-09-30"
    with pytest.raises(FilingNotFound):  # an early date again: no request
        store2.ensure("S1", "0000000001", date(2001, 1, 1))
    assert len(http.feeds) == 1
