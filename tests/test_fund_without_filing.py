"""Task 3.28 (a): a held fund with an SEC series and no stored filing is asked for again."""

import gzip
import shutil
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV
from portfolio_xray.http import NotRecorded, Response
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sec.nport import ARCHIVE, FEED_URL
from portfolio_xray.sync import run_sync
from test_lookup_age import Counting, Refusing, _held

VOO_XML = Path(__file__).parent / "fixtures/nport/VOO_S000002839_2026-09-30.xml"
SERIES, CIK, ACC = "S000002839", "0000036405", "0000036405-26-000001"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv("SEC_USER_AGENT", "Test Person person@example.invalid")
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "no-bundle.gz"))  # nothing stored


class Sec(Refusing):
    """SEC answers the feed and the filing, or refuses everything, or has no filing."""

    def __init__(self, tmp, mode):
        super().__init__(tmp)
        self.mode, self.feeds = mode, 0

    def _send(self, method, url, params, body):
        self.asked.append(url)
        if url == FEED_URL:
            self.feeds += 1
            if self.mode == "refuse":
                raise NotRecorded("offline")
            if self.mode == "empty":
                return Response(200, b"<feed></feed>")
            return Response(
                200,
                f"<feed><entry><accession-number>{ACC}</accession-number>"
                "<filing-date>2026-10-30</filing-date></entry></feed>".encode(),
            )
        if url == ARCHIVE.format(cik=str(int(CIK)), acc=ACC.replace("-", "")):
            return Response(200, VOO_XML.read_bytes())
        if "openfigi" in url:  # no identifier is known: the names stay in "other names" leaves
            import json

            return Response(
                200,
                json.dumps([{"warning": "No identifier found."}] * len(body)).encode(),
            )
        raise NotRecorded("offline")


def seeded(tmp_path, mode):
    """A data folder whose fund list knows VOO, run against SEC in `mode`."""
    data = tmp_path / "data"
    ctx = cli.make_context(data, FixedSalt("a"), Counting(), http=Sec(tmp_path / "n0", mode))
    ctx.repo.replace_funds([("VOO", CIK, SERIES, "C000007800")])
    return ctx


def methods(ctx):
    return {
        r[0]
        for r in ctx.repo.conn.execute(
            "SELECT e.method FROM exposures e JOIN positions p USING(position_id) "
            "WHERE p.symbol = 'VOO'"
        )
    }


def test_the_next_run_asks_sec_for_a_held_fund_that_has_no_stored_filing(tmp_path):
    ctx = seeded(tmp_path, "refuse")
    try:
        shutil.copy(_held(tmp_path, ["VOO"]), ctx.paths.inbox / "a.csv")
        rep = run_sync(ctx)
        assert methods(ctx) == {"fund_level"}
        assert rep["refresh_failures"]["missing"] >= 1 and rep["refresh_failures"]["line"]
        assert not ctx.repo.list_filings(SERIES)
    finally:
        ctx.repo.close()
    http = Sec(tmp_path / "n1", "answer")  # SEC is back; nothing new in the inbox
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=http)
    try:
        rep2 = run_sync(ctx2)
        assert http.feeds >= 1  # asked for the fund
        assert ctx2.repo.list_filings(SERIES)
        assert "lookthrough" in methods(ctx2)
        assert rep2["refresh_failures"]["line"] is None
    finally:
        ctx2.repo.close()


def test_a_fund_with_no_filing_at_sec_is_asked_once_per_run(tmp_path):
    ctx = seeded(tmp_path, "empty")
    http = Sec(tmp_path / "n1", "empty")
    ctx.repo.close()
    ctx = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=http)
    try:
        f = _held(tmp_path, ["VOO"])
        shutil.copy(f, ctx.paths.inbox / "a.csv")
        text = f.read_text().replace("2026-11-20", "2026-10-20")  # another statement date
        (ctx.paths.inbox / "b.csv").write_text(text.replace("A-1", "A-2"))
        run_sync(ctx)
        assert http.feeds == 1  # not once per position, date or step
        assert methods(ctx) == {"fund_level"}
    finally:
        ctx.repo.close()
    http2 = Sec(tmp_path / "n2", "empty")
    ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(), http=http2)
    try:
        run_sync(ctx2)
        assert http2.feeds == 0  # 3.29: SEC said none, so the next run does not ask again
    finally:
        ctx2.repo.close()
    assert gzip and Path
