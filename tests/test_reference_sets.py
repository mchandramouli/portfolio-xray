"""classify/reference_sets.py on the recorded reference-ETF filings. Offline."""

import gzip
import json
from pathlib import Path

import pytest

from portfolio_xray.classify.reference_sets import (
    SET_FUNDS,
    Placement,
    ReferenceIndex,
    build_sets,
    cap_from_breakpoints,
    place,
)
from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.figi import FigiResolver
from portfolio_xray.http import HttpClient, Recorder, Response
from portfolio_xray.sec.nport import NPortStore, parse_nport, store
from portfolio_xray.sec.tickers import TickerMap

FIX = Path(__file__).parent / "fixtures"
NOT_FOUND = {"warning": "No identifier found."}


class StubFigi:
    def __init__(self):
        cusip = json.loads((FIX / "figi" / "voo.json").read_text())
        cusip.update(json.loads((FIX / "figi" / "reference.json").read_text()))
        self.by = {
            "ID_CUSIP": cusip,
            "ID_ISIN": json.loads((FIX / "figi" / "voo31_isin.json").read_text()),
        }

    def post_json(self, url, body):
        out = [self.by[j["idType"]].get(j["idValue"], NOT_FOUND) for j in body]
        return Response(200, json.dumps(out).encode())


@pytest.fixture(scope="module")
def built():
    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    sample = json.loads((FIX / "sec" / "company_tickers_mf_sample.json").read_text())
    repo.replace_funds([(r[3], str(r[0]).zfill(10), r[1], r[2]) for r in sample["data"]])
    ref_series = {r[1] for r in sample["data"] if r[3] in SET_FUNDS}
    for path in (FIX / "nport").glob("*.xml.gz"):
        p = parse_nport(gzip.decompress(path.read_bytes()))
        if p.series_id in ref_series:
            store(repo, p, f"acc-{p.series_id}")
    offline = HttpClient(mode="replay", recorder=Recorder(Path("/nonexistent")))
    figi = FigiResolver(repo, StubFigi(), sleep=lambda s: None)
    sizes = build_sets(repo, NPortStore(repo, offline), TickerMap(repo, offline), figi)
    return repo, sizes


def sid_of(repo, name_part):
    r = repo.conn.execute(
        "SELECT security_id FROM securities WHERE UPPER(name) LIKE ? AND security_id LIKE 'BBG%'",
        (f"%{name_part.upper()}%",),
    ).fetchone()
    assert r, name_part
    return r[0]


def test_every_reference_set_is_built(built):
    repo, sizes = built
    assert set(sizes) == set(SET_FUNDS.values())
    assert all(n > 100 for n in sizes.values())
    # the recorded FIGI answers cover VTI's names up to ~97% of its weight, not all ~3,500
    assert sizes["us"] > 1000


def test_chubb_linde_and_medtronic_classify_as_us(built):
    repo, _ = built
    idx = ReferenceIndex(repo)
    for name in ("CHUBB", "LINDE", "MEDTRONIC"):
        assert idx.placement(sid_of(repo, name)).us, name


def test_a_foreign_company_is_not_us(built):
    repo, _ = built
    idx = ReferenceIndex(repo)
    # a name that is in no US set: take any security the VXUS filing resolved
    r = repo.conn.execute(
        "SELECT security_id FROM securities WHERE security_id LIKE 'BBG%' "
        "AND security_id NOT IN (SELECT security_id FROM reference_sets) LIMIT 1"
    ).fetchone()
    if r:
        assert not idx.placement(r[0]).us


def test_large_cap_names_and_a_small_cap_name(built):
    repo, _ = built
    idx = ReferenceIndex(repo)
    assert idx.placement(sid_of(repo, "NVIDIA")).cap == "Large"
    small = repo.conn.execute(
        "SELECT security_id FROM reference_sets WHERE set_name = 'cap:small' LIMIT 1"
    ).fetchone()[0]
    assert idx.placement(small).cap == "Small"


def test_style_comes_from_the_growth_and_value_sets(built):
    repo, _ = built
    idx = ReferenceIndex(repo)
    growth_only = repo.conn.execute(
        "SELECT g.security_id FROM reference_sets g WHERE g.set_name = 'style:growth:large' "
        "AND g.security_id NOT IN (SELECT security_id FROM reference_sets "
        "WHERE set_name = 'style:value:large') LIMIT 1"
    ).fetchone()[0]
    assert idx.placement(growth_only).style == "Growth"
    value_only = repo.conn.execute(
        "SELECT g.security_id FROM reference_sets g WHERE g.set_name = 'style:value:large' "
        "AND g.security_id NOT IN (SELECT security_id FROM reference_sets "
        "WHERE set_name = 'style:growth:large') LIMIT 1"
    ).fetchone()[0]
    assert idx.placement(value_only).style == "Value"


def test_a_stock_in_both_growth_and_value_sets_is_blend(built):
    repo, _ = built
    both = repo.conn.execute(
        "SELECT g.security_id FROM reference_sets g JOIN reference_sets v "
        "ON v.security_id = g.security_id AND v.set_name = 'style:value:large' "
        "WHERE g.set_name = 'style:growth:large' LIMIT 1"
    ).fetchone()
    assert both, "expected overlap between IVW and IVE in the recorded data"
    assert ReferenceIndex(repo).placement(both[0]).style == "Blend"


def test_place_rules_without_the_database():
    assert place({"us", "cap:large", "style:growth:large"}) == Placement(True, "Large", "Growth")
    assert place({"cap:mid", "style:growth:mid", "style:value:mid"}).style == "Blend"
    assert place({"cap:small"}).style == "Blend"  # in neither style set
    assert place({"us"}) == Placement(True, "Unknown", "Unknown")
    assert place(set()) == Placement(False, "Unknown", "Unknown")
    assert place({"cap:large", "style:growth:mid"}).style == "Blend"  # style set of another cap


def test_unknown_security_and_missing_id(built):
    repo, _ = built
    idx = ReferenceIndex(repo)
    assert idx.placement("BBG_NOT_THERE") == Placement(False, "Unknown", "Unknown")
    assert idx.placement(None) == Placement(False, "Unknown", "Unknown")


def test_rebuilding_replaces_a_set():
    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    repo.replace_reference_set("cap:large", {"A": "2026-06-30", "B": "2026-06-30"})
    repo.replace_reference_set("cap:large", {"X": "2026-09-30"})
    assert repo.reference_set_names() == {"cap:large": 1}
    assert repo.reference_period("cap:large") == "2026-09-30"


def test_breakpoints_fall_back_to_the_sets_not_fixed_dollars():
    assert cap_from_breakpoints(50_000_000_000, 15_000_000_000, 3_000_000_000) == "Large"
    assert cap_from_breakpoints(5_000_000_000, 15_000_000_000, 3_000_000_000) == "Mid"
    assert cap_from_breakpoints(1_000_000_000, 15_000_000_000, 3_000_000_000) == "Small"
    assert cap_from_breakpoints(None, 15_000_000_000, 3_000_000_000) == "Unknown"
    assert cap_from_breakpoints(5, None, None) == "Unknown"
