"""figi.py on the recorded OpenFIGI responses. Offline: a stub answers from the fixtures."""

import json
from pathlib import Path

import pytest

from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.figi import (
    BATCH,
    FigiError,
    FigiResolver,
    is_equity,
    pick_listing,
    security_id_of,
)
from portfolio_xray.http import Response
from portfolio_xray.sec.nport import parse_nport

FIX = Path(__file__).parent / "fixtures"
FIGI = FIX / "figi"
VOO_XML = FIX / "nport" / "VOO_S000002839_2026-09-30.xml"
NOT_FOUND = {"warning": "No identifier found."}


class StubHttp:
    """Answers OpenFIGI jobs from recorded per-identifier responses."""

    def __init__(self, by_cusip=None, by_isin=None, fail_first=0):
        self.by = {"ID_CUSIP": by_cusip or {}, "ID_ISIN": by_isin or {}}
        self.requests: list[list[dict]] = []
        self.fail_first = fail_first

    def post_json(self, url, body):
        assert url == "https://api.openfigi.com/v3/mapping"
        if self.fail_first > 0:
            self.fail_first -= 1
            return Response(429, b"slow down")
        self.requests.append(body)
        out = [self.by[j["idType"]].get(j["idValue"], NOT_FOUND) for j in body]
        return Response(200, json.dumps(out).encode())


@pytest.fixture(scope="module")
def voo_rows():
    return [dict(h) for h in parse_nport(VOO_XML.read_bytes()).holdings]


@pytest.fixture(scope="module")
def recorded():
    return (
        json.loads((FIGI / "voo.json").read_text()),
        json.loads((FIGI / "voo31_isin.json").read_text()),
    )


def repo_mem() -> Repo:
    conn = connect(":memory:")
    migrate(conn)
    return Repo(conn)


def voo_names(rows):
    return [r for r in rows if is_equity(r) and (r["cusip"] or r["isin"])]


def test_all_503_voo_names_resolve_from_recorded_responses(voo_rows, recorded):
    cusip, isin = recorded
    http = StubHttp(cusip, isin)
    res = FigiResolver(repo_mem(), http, sleep=lambda s: None)
    names = voo_names(voo_rows)
    assert len(names) == 503
    out = res.resolve_rows(names)
    assert sum(1 for r in names if out.get(r["line_no"])) == 503


def test_cusip_first_then_isin_for_misses_only(voo_rows, recorded):
    cusip, isin = recorded
    http = StubHttp(cusip, isin)
    FigiResolver(repo_mem(), http, sleep=lambda s: None).resolve_rows(voo_names(voo_rows))
    kinds = [j["idType"] for batch in http.requests for j in batch]
    assert kinds.count("ID_CUSIP") == 503 and kinds.count("ID_ISIN") == 31
    assert all(len(b) <= BATCH for b in http.requests)
    assert len(http.requests) == 51 + 4  # 503/10 and 31/10, rounded up


def test_second_run_makes_no_requests(voo_rows, recorded):
    cusip, isin = recorded
    repo = repo_mem()
    first = StubHttp(cusip, isin)
    a = FigiResolver(repo, first, sleep=lambda s: None).resolve_rows(voo_names(voo_rows))
    second = StubHttp(cusip, isin)
    b = FigiResolver(repo, second, sleep=lambda s: None).resolve_rows(voo_names(voo_rows))
    assert second.requests == [] and a == b


def test_misses_are_stored_and_not_asked_again():
    repo = repo_mem()
    row = {"line_no": 1, "asset_category": "EC", "cusip": "000000000", "isin": None}
    h1 = StubHttp()
    FigiResolver(repo, h1, sleep=lambda s: None).resolve_rows([row])
    assert len(h1.requests) == 1
    assert repo.get_identifiers("CUSIP", ["000000000"]) == {"000000000": None}
    h2 = StubHttp()
    out = FigiResolver(repo, h2, sleep=lambda s: None).resolve_rows([row])
    assert h2.requests == [] and out == {1: None}


def test_debt_and_other_rows_are_never_looked_up():
    rows = [
        {"line_no": 1, "asset_category": "DBT", "cusip": "912828ZT0", "isin": "US912828ZT04"},
        {"line_no": 2, "asset_category": "ABS-MBS", "cusip": "3140X7ZZ0", "isin": None},
        {"line_no": 3, "asset_category": "STIV", "cusip": "92206C409", "isin": None},
        {"line_no": 4, "asset_category": "DE", "cusip": None, "isin": None},
    ]
    http = StubHttp()
    out = FigiResolver(repo_mem(), http, sleep=lambda s: None).resolve_rows(rows)
    assert http.requests == [] and out == {}


def test_us_listing_preferred_and_share_class_figi_is_the_id(recorded):
    _, isin = recorded
    data = isin["IE00B4BNMY34"]["data"]  # Accenture: a US listing exists but is not first
    assert len(data) > 1 and data[0]["exchCode"] != "US"
    assert any(x["exchCode"] == "US" for x in data)
    chosen = pick_listing(data)
    assert chosen["exchCode"] == "US"
    assert security_id_of(chosen) == chosen["shareClassFIGI"]


def test_no_us_listing_keeps_the_figi_and_no_ticker():
    listing = {
        "figi": "BBG0000000F1", "compositeFIGI": "BBG0000000C1", "shareClassFIGI": "BBG0000000S1",
        "exchCode": "JT", "ticker": "7203", "marketSector": "Equity", "name": "TOYOTA",
        "securityType": "Common Stock",
    }  # fmt: skip
    repo = repo_mem()
    http = StubHttp(by_isin={"JP3633400001": {"data": [listing]}})
    row = {"line_no": 1, "asset_category": "EC", "cusip": None, "isin": "JP3633400001"}
    out = FigiResolver(repo, http, sleep=lambda s: None).resolve_rows([row])
    assert out == {1: "BBG0000000S1"}
    sec = repo.get_security("BBG0000000S1")
    assert sec["ticker"] is None and sec["isin"] == "JP3633400001" and sec["name"] == "TOYOTA"


def test_us_listing_stores_normalised_ticker():
    listing = {
        "figi": "BBG0000001", "shareClassFIGI": "BBG000SC1", "exchCode": "US", "ticker": "BRK/B",
        "marketSector": "Equity", "name": "BERKSHIRE", "securityType": "Common Stock",
    }  # fmt: skip
    repo = repo_mem()
    http = StubHttp(by_cusip={"084670702": {"data": [listing]}})
    row = {"line_no": 1, "asset_category": "EC", "cusip": "084670702", "isin": None}
    FigiResolver(repo, http, sleep=lambda s: None).resolve_rows([row])
    assert repo.get_security("BBG000SC1")["ticker"] == "BRK-B"


def test_same_company_from_two_funds_gets_one_id(recorded):
    cusip, _ = recorded
    repo = repo_mem()
    http = StubHttp(cusip)
    cu = next(iter(cusip))
    rows = [
        {"line_no": 1, "asset_category": "EC", "cusip": cu, "isin": None},
        {"line_no": 9, "asset_category": "EC", "cusip": cu, "isin": None},
    ]
    out = FigiResolver(repo, http, sleep=lambda s: None).resolve_rows(rows)
    assert out[1] == out[9] and len(http.requests[0]) == 1  # asked once


def test_resolve_filing_writes_security_ids(voo_rows, recorded):
    from portfolio_xray.sec.nport import parse_nport, store

    cusip, isin = recorded
    repo = repo_mem()
    fid = store(repo, parse_nport(VOO_XML.read_bytes()), "A")
    FigiResolver(repo, StubHttp(cusip, isin), sleep=lambda s: None).resolve_filing(fid)
    rows = repo.holdings_of(fid)
    eq = [r for r in rows if r["asset_category"] == "EC"]
    assert sum(1 for r in eq if r["security_id"]) == 503
    assert all(r["security_id"] is None for r in rows if r["asset_category"] != "EC")


def test_provider_data_survives_a_later_identity_update():
    repo = repo_mem()
    repo.put_security("SC1", ticker="X", name="X Inc", sector="Technology", country="US")
    repo.upsert_security_identity("SC1", figi="F", name=None, isin="US0000000001")
    s = repo.get_security("SC1")
    assert s["sector"] == "Technology" and s["name"] == "X Inc" and s["isin"] == "US0000000001"


def test_collective_trusts_do_not_resolve():
    cits = json.loads((FIGI / "cits.json").read_text())
    http = StubHttp(by_cusip=cits)
    rows = [
        {"line_no": i, "asset_category": "EC", "cusip": c, "isin": None} for i, c in enumerate(cits)
    ]
    out = FigiResolver(repo_mem(), http, sleep=lambda s: None).resolve_rows(rows)
    assert all(v is None for v in out.values())


def test_rate_limit_answer_is_retried():
    row = {"line_no": 1, "asset_category": "EC", "cusip": "000000000", "isin": None}
    waits = []
    http = StubHttp(fail_first=2)
    FigiResolver(repo_mem(), http, sleep=waits.append, retry_wait=1).resolve_rows([row])
    assert waits == [1, 2] and len(http.requests) == 1


def test_gives_up_after_repeated_rate_limits():
    row = {"line_no": 1, "asset_category": "EC", "cusip": "000000000", "isin": None}
    with pytest.raises(FigiError):
        FigiResolver(
            repo_mem(), StubHttp(fail_first=99), sleep=lambda s: None, retries=3
        ).resolve_rows([row])


def test_malformed_identifiers_are_not_sent():
    rows = [{"line_no": 1, "asset_category": "EC", "cusip": "N/A", "isin": "bad"}]
    http = StubHttp()
    assert FigiResolver(repo_mem(), http, sleep=lambda s: None).resolve_rows(rows) == {1: None}
    assert http.requests == []


# --- optional OpenFIGI key (task 3.3) -----------------------------------------------------
KEY = "test-key-0123456789"


class KeyedHttp(StubHttp):
    has_figi_key = True


def test_without_a_key_the_batch_is_ten(voo_rows, recorded):
    cusip, isin = recorded
    http = StubHttp(cusip, isin)
    res = FigiResolver(repo_mem(), http, sleep=lambda s: None)
    assert res.batch_size == 10
    res.resolve_rows(voo_names(voo_rows))
    assert max(len(b) for b in http.requests) == 10 and len(http.requests) == 55


def test_with_a_key_the_batch_is_one_hundred(voo_rows, recorded):
    cusip, isin = recorded
    http = KeyedHttp(cusip, isin)
    res = FigiResolver(repo_mem(), http, sleep=lambda s: None)
    assert res.batch_size == 100
    out = res.resolve_rows(voo_names(voo_rows))
    assert max(len(b) for b in http.requests) == 100
    assert len(http.requests) == 6 + 1  # 503 CUSIPs in 6 requests, 31 ISINs in 1
    assert sum(1 for v in out.values() if v) == 503


def test_the_key_header_and_faster_rate_apply_to_openfigi_only():
    import httpx

    from portfolio_xray.http import FIGI_KEY_POLICY, FIGI_POLICY, HttpClient

    plain = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    keyed = HttpClient(
        openfigi_key=KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200))
    )
    assert plain.policy_for("api.openfigi.com") == FIGI_POLICY
    assert keyed.policy_for("api.openfigi.com") == FIGI_KEY_POLICY
    assert FIGI_KEY_POLICY.min_interval < FIGI_POLICY.min_interval
    assert keyed.headers_for("api.openfigi.com")["X-OPENFIGI-APIKEY"] == KEY
    assert "X-OPENFIGI-APIKEY" not in keyed.headers_for("query1.finance.yahoo.com")
    assert KEY not in repr(keyed) and not plain.has_figi_key and keyed.has_figi_key


def test_the_key_is_not_in_a_recording_or_an_error(tmp_path):
    import httpx

    from portfolio_xray.http import HttpClient, Recorder

    seen = []

    def handler(req):
        seen.append(req.headers.get("x-openfigi-apikey"))
        return httpx.Response(500 if req.url.path == "/bad" else 200, json=[{"data": []}])

    c = HttpClient(
        openfigi_key=KEY, mode="record", recorder=Recorder(tmp_path),
        transport=httpx.MockTransport(handler), sleep=lambda s: None,
    )  # fmt: skip
    c.post_json("https://api.openfigi.com/v3/mapping", [{"idType": "TICKER", "idValue": "X"}])
    assert seen == [KEY]
    assert all(KEY not in p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    from portfolio_xray.figi import FigiError, FigiResolver

    class Bad:
        has_figi_key = True

        def post_json(self, url, body):
            return type("R", (), {"status": 403, "ok": False})()

    with pytest.raises(FigiError) as e:
        FigiResolver(repo_mem(), Bad(), sleep=lambda s: None)._post([{"idType": "x"}])
    assert KEY not in str(e.value)


def test_make_context_passes_the_key_from_the_environment(tmp_path, monkeypatch):
    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt

    monkeypatch.setenv("OPENFIGI_API_KEY", KEY)
    monkeypatch.setenv("SEC_USER_AGENT", "test-contact")
    ctx = cli.make_context(tmp_path, FixedSalt(), raw_fetch=lambda t: None)
    assert ctx.classifier.figi.http.has_figi_key
    monkeypatch.delenv("OPENFIGI_API_KEY")
    ctx = cli.make_context(tmp_path / "b", FixedSalt(), raw_fetch=lambda t: None)
    assert not ctx.classifier.figi.http.has_figi_key
