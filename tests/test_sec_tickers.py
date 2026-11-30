"""sec/tickers.py on a trimmed copy of SEC's public file. Offline (mock transport)."""

from pathlib import Path

import httpx

from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.http import HttpClient, Recorder
from portfolio_xray.sec.tickers import TICKERS_URL, TickerMap

FIX = Path(__file__).parent / "fixtures" / "sec" / "company_tickers_mf_sample.json"


def make(max_age_days=30):
    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(200, content=FIX.read_bytes())

    http = HttpClient(sec_contact="test contact", transport=httpx.MockTransport(handler))
    return TickerMap(repo, http, max_age_days), repo, calls


def test_voo_vti_vb_share_a_cik_but_have_three_series():
    m, _, _ = make()
    got = [m.lookup(t) for t in ("VOO", "VTI", "VB")]
    assert all(got)
    assert len({g.cik for g in got}) == 1
    assert len({g.series_id for g in got}) == 3
    assert m.lookup("VOO").series_id == "S000002839"
    assert m.lookup("VOO").cik == "0000036405"


def test_iau_and_spy_are_not_in_the_file():
    m, _, _ = make()
    assert m.lookup("IAU") is None and m.lookup("SPY") is None


def test_no_symbol_returns_none_without_fetching():
    m, _, calls = make()
    assert m.lookup(None) is None and m.lookup("") is None
    assert calls == []


def test_cached_in_funds_table_and_fetched_once():
    m, repo, calls = make()
    m.lookup("VOO")
    m.lookup("VTI")
    assert calls == [TICKERS_URL]
    assert repo.get_fund("VOO")["series_id"] == "S000002839"
    # a new map object on the same database reuses the cache
    offline = HttpClient(mode="replay", recorder=Recorder(Path("/nonexistent")))
    m2 = TickerMap(repo, offline)
    assert m2.lookup("VXUS").series_id == "S000002932"


def test_stale_cache_is_refreshed():
    m, repo, calls = make(max_age_days=30)
    m.load()
    repo.conn.execute("UPDATE funds SET fetched_at = '2020-01-01T00:00:00+00:00'")
    repo.conn.commit()
    assert m.load() > 0 and len(calls) == 2


def test_symbol_forms_are_normalised():
    m, _, _ = make()
    assert m.lookup("voo").ticker == "VOO"
    assert m.lookup("VOO*").ticker == "VOO"
