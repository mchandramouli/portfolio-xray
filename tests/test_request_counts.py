"""Task 3.30 (c): the run report counts requests per host, as counts only."""

import json

import httpx
import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.http import HttpClient, NotRecorded, Response
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sec.nport import FEED_URL
from portfolio_xray.sync import run_sync
from test_lookup_age import Counting, Refusing, run_samples
from test_never_looked_through import OffersAFiling

CONTACT = "Test Person person@example.invalid"
ZERO = {"sent": 0, "failed": {"total": 0, "429": 0, "5xx": 0, "timeout": 0, "other": 0}}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))


def test_run_one_equals_the_stubs_own_counts_and_run_two_is_zero(tmp_path):
    http = OffersAFiling(tmp_path / "n")
    fetch = Counting()
    ctx, rep = run_samples(tmp_path, http=http, fetch=fetch)
    try:
        req = rep["requests"]
        sec_stub = len(http.feeds) + len(http.downloads)
        assert sec_stub == 2  # the child's feed and its filing
        assert req["sec.gov"]["sent"] == sec_stub
        assert req["api.openfigi.com"]["sent"] == len([u for u in http.asked if "openfigi" in u])
        assert req["data_provider"]["sent"] == len(fetch.calls)
        assert all(v["failed"]["total"] == 0 for v in req.values())
    finally:
        ctx.repo.close()
    ctx2 = cli.make_context(
        tmp_path / "data", FixedSalt("a"), Counting(), http=OffersAFiling(tmp_path / "m")
    )
    try:
        rep2 = run_sync(ctx2)  # an empty inbox
        assert rep2["requests"] == {
            h: ZERO for h in ("sec.gov", "api.openfigi.com", "data_provider")
        }
    finally:
        ctx2.repo.close()


class Transport(httpx.BaseTransport):
    def __init__(self, plan):
        self.plan = list(plan)

    def handle_request(self, request):
        step = self.plan.pop(0)
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step, content=b"x", request=request)


def test_each_failure_lands_in_its_own_column_and_nothing_names_a_url_or_item():
    plan = [200, 429, 503, 404, httpx.ReadTimeout("slow"), httpx.ConnectError("down")]
    c = HttpClient(
        sec_contact=CONTACT, transport=Transport(plan), sleep=lambda s: None, clock=lambda: 0.0
    )
    for _ in range(4):
        c.get("https://www.sec.gov/x")
    for _ in range(2):
        with pytest.raises(httpx.HTTPError):
            c.get("https://data.sec.gov/y")
    got = c.counts.take()
    assert list(got) == ["sec.gov"]  # every SEC host under one name
    assert got["sec.gov"] == {
        "sent": 6, "failed": {"total": 5, "429": 1, "5xx": 1, "timeout": 1, "other": 2},
    }  # fmt: skip
    text = json.dumps(got)
    assert "http" not in text and "sec.gov/x" not in text


def test_a_request_that_was_never_sent_is_not_counted():
    c = HttpClient(sec_contact=None, transport=Transport([]))
    with pytest.raises(Exception):  # noqa: B017
        c.get("https://www.sec.gov/x")  # no contact: nothing is sent
    assert c.counts.take() == {}
    assert c.requests_made == 0


def test_a_503_and_a_timeout_are_counted_in_a_run_report(tmp_path):
    # a run whose SEC answers 503 for every feed: counted under 5xx
    class Busy(HttpClient):
        def __init__(self, tmp):
            from portfolio_xray.http import Recorder

            super().__init__(sec_contact=CONTACT, mode="replay", recorder=Recorder(tmp))

        def _send(self, method, url, params, body):
            if url == FEED_URL:
                return Response(503, b"busy")
            raise NotRecorded("offline")

    ctx, rep = run_samples(tmp_path, http=Busy(tmp_path / "n"), fetch=Counting())
    try:
        sec = rep["requests"]["sec.gov"]
        assert sec["sent"] >= 1 and sec["failed"]["5xx"] == sec["sent"]
        assert sec["failed"]["timeout"] == 0 and sec["failed"]["total"] == sec["sent"]
    finally:
        ctx.repo.close()


def test_the_data_provider_counts_lookups_and_their_failures(tmp_path):
    from portfolio_xray.providers.base import ProviderError

    def fetch(t):
        if t == "AAPL":
            raise ProviderError("AAPL: ReadTimeout")
        if t == "MSFT":
            raise ProviderError("MSFT: YFRateLimitError")
        return None

    ctx = cli.make_context(tmp_path / "d", FixedSalt("a"), fetch, http=Refusing(tmp_path / "n"))
    try:
        inner = ctx.classifier.provider.inner
        for t in ("AAPL", "MSFT", "IBM", "KO"):
            try:
                inner.security(t)
            except ProviderError:
                pass
        got = inner.counts.take()["yahoo finance"]
        assert got == {
            "sent": 4, "failed": {"total": 2, "429": 1, "5xx": 0, "timeout": 1, "other": 0},
        }  # fmt: skip
    finally:
        ctx.repo.close()
