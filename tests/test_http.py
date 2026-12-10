"""http.py: per-host headers and limits, record and replay. All offline (mock transport)."""

import json

import httpx
import pytest

from portfolio_xray.http import (
    CLIENT_NAME,
    HttpClient,
    NotRecorded,
    Recorder,
    SecContactMissing,
    is_sec_host,
)

CONTACT = "Test Agent test-contact-token"  # not a real contact


def make(handler, **kw):
    seen = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return handler(req)

    client = HttpClient(transport=httpx.MockTransport(wrapped), **kw)
    return client, seen


def ok(_req):
    return httpx.Response(200, json={"ok": True})


def test_sec_hosts_recognised():
    assert is_sec_host("www.sec.gov") and is_sec_host("data.sec.gov") and is_sec_host("sec.gov")
    assert not is_sec_host("notsec.gov") and not is_sec_host("sec.gov.evil.com")
    assert not is_sec_host("api.openfigi.com")


def test_sec_request_carries_contact():
    c, seen = make(ok, sec_contact=CONTACT)
    c.get("https://data.sec.gov/submissions/CIK0000036405.json")
    assert seen[0].headers["user-agent"] == CONTACT


@pytest.mark.parametrize(
    "url",
    [
        "https://api.openfigi.com/v3/mapping",
        "https://query1.finance.yahoo.com/x",
        "https://example.com/",
        "https://sec.gov.example.com/",
    ],
)
def test_non_sec_host_never_carries_contact(url):
    c, seen = make(ok, sec_contact=CONTACT, openfigi_key="k")
    c.get(url)
    c.post_json(url, [{"idType": "ID_ISIN", "idValue": "X"}])
    for req in seen:
        assert req.headers["user-agent"] == CLIENT_NAME
        blob = str(req.headers) + str(req.url) + req.content.decode()
        assert CONTACT not in blob


def test_figi_key_only_goes_to_figi():
    c, seen = make(ok, openfigi_key="secret-key")
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    c.get("https://example.com/")
    assert seen[0].headers["x-openfigi-apikey"] == "secret-key"
    assert "x-openfigi-apikey" not in seen[1].headers


@pytest.mark.parametrize("contact", [None, "", "   "])
def test_no_sec_request_without_contact(contact):
    c, seen = make(ok, sec_contact=contact)
    with pytest.raises(SecContactMissing):
        c.get("https://www.sec.gov/files/company_tickers_mf.json")
    assert seen == [] and c.requests_made == 0


def test_non_sec_works_without_contact():
    c, seen = make(ok)
    assert c.get("https://example.com/").ok
    assert len(seen) == 1


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_rate_limit_per_host():
    clk = FakeClock()
    c, _ = make(ok, clock=clk.now, sleep=clk.sleep)
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    assert clk.slept == [pytest.approx(2.5)]  # 25 a minute without a key
    c.get("https://example.com/a")
    c.get("https://example.com/b")
    assert clk.slept == [pytest.approx(2.5)]  # other hosts are not slowed


def test_rate_limit_with_key_is_faster():
    clk = FakeClock()
    c, _ = make(ok, clock=clk.now, sleep=clk.sleep, openfigi_key="k")
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    assert clk.slept == [pytest.approx(0.25)]


def test_sec_limit_under_ten_a_second():
    clk = FakeClock()
    c, _ = make(ok, sec_contact=CONTACT, clock=clk.now, sleep=clk.sleep)
    for _ in range(3):
        c.get("https://www.sec.gov/a")
    assert len(clk.slept) == 2 and all(s >= 0.1 for s in clk.slept)


def test_record_then_replay(tmp_path):
    rec = Recorder(tmp_path)
    c, _ = make(lambda r: httpx.Response(200, json={"n": 1}), mode="record", recorder=rec)
    a = c.post_json("https://api.openfigi.com/v3/mapping", [{"idType": "ID_ISIN", "idValue": "A"}])
    b = c.get("https://example.com/q", params={"x": "1"})
    assert a.json() == {"n": 1} and c.requests_made == 2

    r = HttpClient(mode="replay", recorder=rec)
    assert r.post_json(
        "https://api.openfigi.com/v3/mapping", [{"idType": "ID_ISIN", "idValue": "A"}]
    ).json() == {"n": 1}
    assert r.get("https://example.com/q", params={"x": "1"}).content == b.content
    assert r.requests_made == 0


def test_replay_miss_raises_and_never_touches_network(tmp_path):
    r = HttpClient(mode="replay", recorder=Recorder(tmp_path))
    with pytest.raises(NotRecorded):
        r.get("https://example.com/unknown")
    assert r.requests_made == 0


def test_replay_needs_no_sec_contact(tmp_path):
    rec = Recorder(tmp_path)
    c, _ = make(ok, sec_contact=CONTACT, mode="record", recorder=rec)
    c.get("https://www.sec.gov/files/x.json")
    r = HttpClient(mode="replay", recorder=rec)  # no contact configured
    assert r.get("https://www.sec.gov/files/x.json").json() == {"ok": True}


def test_recorded_files_hold_no_request_headers_or_contact(tmp_path):
    rec = Recorder(tmp_path)
    c, _ = make(ok, sec_contact=CONTACT, openfigi_key="secret-key", mode="record", recorder=rec)
    c.get("https://www.sec.gov/files/x.json")
    c.post_json("https://api.openfigi.com/v3/mapping", [])
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 2
    for f in files:
        text = f.read_text().lower()
        assert CONTACT.lower() not in text and "secret-key" not in text
        assert "user-agent" not in text and "headers" not in text
        assert set(json.loads(text)) <= {"method", "url", "params", "body", "status", "text", "b64"}


def test_record_skips_server_errors(tmp_path):
    rec = Recorder(tmp_path)
    c, _ = make(lambda r: httpx.Response(503, text="busy"), mode="record", recorder=rec)
    assert c.get("https://example.com/").status == 503
    assert list(tmp_path.glob("*.json")) == []


def test_binary_body_round_trips(tmp_path):
    rec = Recorder(tmp_path)
    blob = bytes(range(256))
    c, _ = make(lambda r: httpx.Response(200, content=blob), mode="record", recorder=rec)
    c.get("https://example.com/bin")
    r = HttpClient(mode="replay", recorder=rec)
    assert r.get("https://example.com/bin").content == blob


def test_gz_fixture_file_is_read(tmp_path):
    import gzip

    rec = Recorder(tmp_path)
    (tmp_path / "big.xml.gz").write_bytes(gzip.compress(b"<x/>"))
    from portfolio_xray.http import request_key

    key = request_key("GET", "https://example.com/big", None, None)
    (tmp_path / f"{key}.json").write_text(json.dumps({"status": 200, "file": "big.xml.gz"}))
    r = HttpClient(mode="replay", recorder=rec)
    assert r.get("https://example.com/big").content == b"<x/>"


def test_bad_mode_and_missing_recorder():
    with pytest.raises(ValueError):
        HttpClient(mode="nope")
    with pytest.raises(ValueError):
        HttpClient(mode="replay")


def test_client_from_config_uses_contact_and_env(monkeypatch):
    from portfolio_xray.config import Config
    from portfolio_xray.http import client_from_config

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    c = client_from_config(Config(sec_user_agent=CONTACT), transport=httpx.MockTransport(ok))
    assert c.headers_for("data.sec.gov")["User-Agent"] == CONTACT
    c = client_from_config(Config(), transport=httpx.MockTransport(ok))
    with pytest.raises(SecContactMissing):
        c.headers_for("www.sec.gov")
    monkeypatch.setenv("SEC_USER_AGENT", "env-contact")
    c = client_from_config(Config(), transport=httpx.MockTransport(ok))
    assert c.headers_for("www.sec.gov")["User-Agent"] == "env-contact"
