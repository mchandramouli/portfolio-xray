"""sec/nport.py on the three recorded filings and recorded per-series feeds. Offline."""

import gzip
import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.http import HttpClient, NotRecorded, Recorder, request_key
from portfolio_xray.sec.nport import (
    ARCHIVE,
    FEED_URL,
    FilingNotFound,
    NPortStore,
    list_feed,
    parse_nport,
    store,
)

FIX = Path(__file__).parent / "fixtures"
NPORT = FIX / "nport"
FILES = {
    "VOO": (
        "S000002839", "36405", "0000036405-26-000657",
        NPORT / "VOO_S000002839_2026-09-30.xml", 518,
    ),
    "VFFVX": (
        "S000029700", "752177", "0000752177-26-000582",
        NPORT / "VFFVX_S000029700_2026-09-30.xml", 7,
    ),
    "BND": (
        "S000002564", "794105", "0000794105-26-000385",
        NPORT / "BND_S000002564_2026-09-30.xml.gz", 16291,
    ),
}  # fmt: skip


def read(path: Path) -> bytes:
    b = path.read_bytes()
    return gzip.decompress(b) if path.suffix == ".gz" else b


@pytest.fixture(scope="module")
def parsed():
    return {k: parse_nport(read(v[3])) for k, v in FILES.items()}


def repo_mem() -> Repo:
    conn = connect(":memory:")
    migrate(conn)
    return Repo(conn)


@pytest.fixture
def replay(tmp_path) -> HttpClient:
    """Recorded feeds plus the three filings, served by a replay-only client."""
    d = tmp_path / "rec"
    shutil.copytree(FIX / "sec" / "recorded", d)
    for _sid, cik, acc, path, _n in FILES.values():
        name = f"{acc}{path.suffix}"
        shutil.copy(path, d / name)
        url = ARCHIVE.format(cik=cik, acc=acc.replace("-", ""))
        key = request_key("GET", url, None, None)
        (d / f"{key}.json").write_text(json.dumps({"status": 200, "file": name}))
    return HttpClient(mode="replay", recorder=Recorder(d))


# --- parsing ----------------------------------------------------------------------------
def test_row_counts_match_the_recorded_filings(parsed):
    for k, v in FILES.items():
        assert len(parsed[k].holdings) == v[4], k


def test_series_and_period(parsed):
    assert parsed["VOO"].series_id == "S000002839" and parsed["VOO"].period_date == "2026-09-30"
    assert parsed["VFFVX"].series_id == "S000029700"
    assert parsed["BND"].series_id == "S000002564"


def test_weights_sum_to_one_over_included_and_other(parsed):
    for p in parsed.values():
        w = [h["weight"] for h in p.holdings if h["bucket"] != "lending_collateral"]
        assert sum(w) == pytest.approx(1.0, abs=1e-9)


def test_voo_buckets(parsed):
    b = [h["bucket"] for h in parsed["VOO"].holdings]
    assert b.count("included") == 507 and b.count("other") == 11
    assert abs(parsed["VOO"].other_weight) < 0.001 and not parsed["VOO"].other_flagged
    futures = [h for h in parsed["VOO"].holdings if h["bucket"] == "other"]
    vals = [h["value_cents"] for h in futures]
    assert sum(vals) < 0 and any(v > 0 for v in vals)  # mixed signs, net negative


def test_bnd_short_tba_rows_are_other_without_a_derivative_element(parsed):
    other = [h for h in parsed["BND"].holdings if h["bucket"] == "other"]
    assert len(other) == 9 and {h["payoff_profile"] for h in other} == {"Short"}


def test_bnd_keeps_maturity_and_issuer_category(parsed):
    rows = parsed["BND"].holdings
    assert sum(1 for h in rows if h["maturity_date"]) >= 16000
    assert {"UST", "CORP", "USGSE", "USGA"} <= {h["issuer_category"] for h in rows}


def test_vffvx_children_are_registered_funds(parsed):
    rf = [h for h in parsed["VFFVX"].holdings if h["issuer_category"] == "RF"]
    assert len(rf) == 5  # four child funds and the liquidity fund


def test_identifiers_and_n_a_placeholders(parsed):
    voo = parsed["VOO"].holdings
    assert sum(1 for h in voo if h["isin"]) >= 503
    assert all(h["cusip"] != "N/A" for h in voo)
    assert all(h["name"] and h["name"] != "N/A" for h in voo)  # derivatives fall back to title


def test_money_is_integer_cents(parsed):
    assert all(isinstance(h["value_cents"], int) for p in parsed.values() for h in p.holdings)
    assert parsed["VOO"].net_assets_cents == 172977852553330


def test_lending_collateral_is_excluded_from_weights():
    xml = read(FILES["VFFVX"][3]).decode()
    marked = xml.replace(
        "<isCashCollateral>N</isCashCollateral>", "<isCashCollateral>Y</isCashCollateral>", 1
    )
    assert marked != xml
    p = parse_nport(marked.encode())
    col = [h for h in p.holdings if h["bucket"] == "lending_collateral"]
    assert len(col) == 1 and col[0]["weight"] is None
    rest = [h["weight"] for h in p.holdings if h["bucket"] != "lending_collateral"]
    assert sum(rest) == pytest.approx(1.0)


def test_not_an_nport_file_is_rejected():
    with pytest.raises(ValueError):
        parse_nport(b"<a xmlns='http://www.sec.gov/edgar/nport'/>")


def test_other_share_flag_fires_above_ten_percent():
    xml = read(FILES["VFFVX"][3]).decode()
    # make the first child fund a short position: its 36% weight moves to "other"
    shorted = xml.replace(
        "<payoffProfile>Long</payoffProfile>", "<payoffProfile>Short</payoffProfile>", 1
    )
    p = parse_nport(shorted.encode())
    assert p.other_flagged


# --- storing ---------------------------------------------------------------------------
def test_store_and_read_back(parsed):
    repo = repo_mem()
    fid = store(repo, parsed["VOO"], "0000036405-26-000657")
    assert len(repo.holdings_of(fid)) == 518
    f = repo.get_filing("S000002839", "2026-09-30")
    assert f["accession_no"] == "0000036405-26-000657"


def test_each_period_is_kept_not_overwritten(parsed):
    repo = repo_mem()
    store(repo, parsed["VOO"], "A1")
    again = store(repo, parsed["VOO"], "A1-dup")  # same period: kept as is
    assert repo.get_filing("S000002839", "2026-09-30")["accession_no"] == "A1"
    assert again == repo.get_filing("S000002839", "2026-09-30")["filing_id"]
    xml = read(FILES["VOO"][3]).decode().replace("2026-09-30", "2026-06-30")
    store(repo, parse_nport(xml.encode()), "A0")
    periods = [r["period_date"] for r in repo.list_filings("S000002839")]
    assert periods == ["2026-09-30", "2026-06-30"]


# --- finding ---------------------------------------------------------------------------
def test_feed_lists_newest_first(replay):
    got = list_feed(replay, "S000002839")
    assert got[0] == ("0000036405-26-000657", "2026-11-27") and len(got) >= 2


def test_ensure_fetches_once_then_serves_from_the_database(replay):
    repo = repo_mem()
    s = NPortStore(repo, replay)
    row = s.ensure("S000002839", "0000036405")
    assert row["period_date"] == "2026-09-30" and len(repo.holdings_of(row["filing_id"])) == 518
    offline = HttpClient(mode="replay", recorder=Recorder(Path("/nonexistent")))
    again = NPortStore(repo, offline).ensure("S000002839", "0000036405")
    assert again["filing_id"] == row["filing_id"]


def test_all_three_filings_through_the_store(replay):
    repo = repo_mem()
    s = NPortStore(repo, replay)
    for _k, (sid, cik, _acc, _p, n) in FILES.items():
        row = s.ensure(sid, cik)
        assert len(repo.holdings_of(row["filing_id"])) == n


def test_as_of_picks_a_filing_on_or_before_the_date(replay):
    repo = repo_mem()
    s = NPortStore(repo, replay)
    s.ensure("S000002839", "36405")
    with pytest.raises((NotRecorded, FilingNotFound)):
        s.ensure("S000002839", "36405", as_of=date(2020, 1, 1))  # nothing that old


def test_no_filing_raises(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    key = request_key(
        "GET", FEED_URL,
        {"action": "getcompany", "CIK": "S0", "type": "NPORT-P", "dateb": "", "owner": "include",
         "count": "10", "output": "atom"}, None,
    )  # fmt: skip
    (d / f"{key}.json").write_text(json.dumps({"status": 200, "text": "<feed></feed>"}))
    s = NPortStore(repo_mem(), HttpClient(mode="replay", recorder=Recorder(d)))
    with pytest.raises(FilingNotFound):
        s.ensure("S0", "1")
