"""Task 3.30 (b): a fund the classifier never looks through is not asked for at SEC.
Offline: the feed is a stub that offers a filing for every fund asked about."""

from pathlib import Path

import pytest

from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.classify.precedence import Classifier
from portfolio_xray.http import NotRecorded, Response
from portfolio_xray.models import Position
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sec.nport import ARCHIVE, FEED_URL
from test_lookup_age import Counting, Refusing, run_samples, shares

CONTACT = "Test Person person@example.invalid"
SAMPLE = Path(__file__).parent / "fixtures/nport/VOO_S000002839_2026-09-30.xml"
KEPT_WHOLE = ["ARCIX", "ECSWX", "QDSRX", "QLERX", "WMPXX"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


class OffersAFiling(Refusing):
    """Every feed offers a filing (the feed's own CIK parameter holds the series id) and every
    filing download answers with a stored sample; counts feed requests and downloads."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self.feeds: list[str] = []
        self.downloads: list[str] = []

    def _send(self, method, url, params, body):
        self.asked.append(url)
        if url == FEED_URL:
            self.feeds.append(params["CIK"])
            acc = "0000000000-26-" + params["CIK"][-6:]
            return Response(
                200,
                f"<feed><entry><accession-number>{acc}</accession-number>"
                "<filing-date>2026-10-30</filing-date></entry></feed>".encode(),
            )
        if url.startswith(ARCHIVE.split("{cik}")[0]):
            self.downloads.append(url)
            return Response(200, SAMPLE.read_bytes())
        if "openfigi" in url:
            n = len(body)
            return Response(
                200, ("[" + ",".join(['{"warning": "No identifier."}'] * n) + "]").encode()
            )
        raise NotRecorded("offline")


def _series(ctx, tickers):
    q = ctx.repo.conn.execute
    return {
        t: (r["series_id"], r["cik"])
        for t in tickers
        if (r := q("SELECT series_id, cik FROM funds WHERE fund_ticker = ?", (t,)).fetchone())
    }


def test_funds_kept_whole_are_not_asked_for_and_the_numbers_do_not_change(tmp_path):
    http = OffersAFiling(tmp_path / "n")
    ctx, rep = run_samples(tmp_path, http=http, fetch=Counting())
    try:
        kept = _series(ctx, KEPT_WHOLE)
        assert len(kept) == 5  # all five have an SEC series in the bundle
        assert not {c for _, c in kept.values()} & set(http.feeds)  # none asked for
        for sid, _ in kept.values():
            assert not ctx.repo.list_filings(sid)  # none stored
        assert http.feeds == ["S000009242"]  # the money-market fund inside GSIMX
        assert len(http.downloads) == 1  # and its filing; nothing for the five kept whole
        s = shares(ctx)
        assert s["total"] == 1098262803 and s["unclassified"] == 0.93
        assert s["lookthrough"] == 32.3
    finally:
        ctx.repo.close()


def test_the_classifier_decides_and_an_unknown_class_is_asked_as_before(tmp_path):
    http = OffersAFiling(tmp_path / "n")
    ctx, _ = run_samples(tmp_path, http=http, fetch=Counting())
    try:
        clf = ctx.classifier

        def kept(sym):
            p = Position(description=f"Held {sym}", market_value=None, symbol=sym)
            return clf.keeps_whole(p)

        assert {t for t in KEPT_WHOLE if kept(t)} == {"ARCIX", "ECSWX", "QDSRX", "WMPXX"}
        # QLERX has no category: it is kept whole by its name, as the statement gives it
        rows = {r["symbol"]: r for r in ctx.repo.held_position_rows()}
        r = rows["QLERX"]
        assert clf.keeps_whole(
            Position(description=r["description"], market_value=None, symbol="QLERX")
        )
        assert not kept("VOO") and not kept("VTI") and not kept("GSIMX")
        assert not kept("NOSUCHFUND")  # no stored profile: asked as today
    finally:
        ctx.repo.close()


def test_without_the_rule_the_five_are_asked_for(tmp_path, monkeypatch):
    """The check above is sensitive: with the skip off, the five are asked (the stub run, 6)."""
    monkeypatch.setattr(Classifier, "keeps_whole", lambda self, p: False)
    http = OffersAFiling(tmp_path / "n")
    ctx, _ = run_samples(tmp_path, http=http, fetch=Counting())
    try:
        kept = {sid for sid, _ in _series(ctx, KEPT_WHOLE).values()}
        assert kept <= set(http.feeds)  # the stub run's five, plus the child inside GSIMX
    finally:
        ctx.repo.close()
