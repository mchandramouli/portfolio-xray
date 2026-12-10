"""lookthrough.py on the recorded filings. Offline: filings are pre-loaded, FIGI is a stub."""

import gzip
import json
from pathlib import Path

import pytest

from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.figi import FigiResolver
from portfolio_xray.http import HttpClient, Recorder, Response
from portfolio_xray.lookthrough import LookThrough, names_to_resolve
from portfolio_xray.sec.nport import NPortStore, parse_nport, store
from portfolio_xray.sec.tickers import TickerMap

FIX = Path(__file__).parent / "fixtures"
NPORT = FIX / "nport"
FILES = {
    "S000002839": NPORT / "VOO_S000002839_2026-09-30.xml",
    "S000029700": NPORT / "VFFVX_S000029700_2026-09-30.xml",
    "S000002564": NPORT / "BND_S000002564_2026-09-30.xml.gz",
    "S000025158": NPORT / "VTBIX_S000025158_2026-09-30.xml.gz",
    "S000067956": NPORT / "VTILX_S000067956_2026-07-31.xml.gz",
    "S000002848": NPORT / "VTI_S000002848_2026-09-30.xml.gz",
    "S000002932": NPORT / "VXUS_S000002932_2026-07-31.xml.gz",
}
NOT_FOUND = {"warning": "No identifier found."}


def read(p: Path) -> bytes:
    b = p.read_bytes()
    return gzip.decompress(b) if p.suffix == ".gz" else b


class StubFigi:
    """OpenFIGI answers from recorded responses; anything else is 'not found'."""

    def __init__(self):
        voo = json.loads((FIX / "figi" / "voo.json").read_text())
        isin = json.loads((FIX / "figi" / "voo31_isin.json").read_text())
        self.by = {"ID_CUSIP": dict(voo), "ID_ISIN": dict(isin)}
        children = json.loads((FIX / "figi" / "vffvx_children.json").read_text())
        for cusip, ans in zip(
            ["921909602", "92203C105", "92211J308", "922908355"], children, strict=True
        ):
            self.by["ID_CUSIP"][cusip] = ans
        self.requests = 0

    def post_json(self, url, body):
        self.requests += 1
        out = [self.by[j["idType"]].get(j["idValue"], NOT_FOUND) for j in body]
        return Response(200, json.dumps(out).encode())


@pytest.fixture(scope="module")
def world():
    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    for sid, path in FILES.items():
        store(repo, parse_nport(read(path)), f"acc-{sid}")
    sample = json.loads((FIX / "sec" / "company_tickers_mf_sample.json").read_text())
    repo.replace_funds([(r[3], str(r[0]).zfill(10), r[1], r[2]) for r in sample["data"]])
    offline = HttpClient(mode="replay", recorder=Recorder(Path("/nonexistent")))
    stub = StubFigi()
    figi = FigiResolver(repo, stub, sleep=lambda s: None)
    lt = LookThrough(repo, NPortStore(repo, offline), TickerMap(repo, offline), figi)
    return repo, lt, stub


def by_kind(res):
    out = {}
    for lf in res.leaves:
        out[lf.kind] = out.get(lf.kind, 0.0) + lf.weight
    return out


def test_voo_sums_to_exactly_one_and_resolves_all_names(world):
    _, lt, _ = world
    res = lt.expand_ticker("VOO")
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    k = by_kind(res)
    assert k.get("tail", 0) < 0.06  # names outside the 95% set
    stocks = [lf for lf in res.leaves if lf.kind == "stock"]
    assert 300 < len(stocks) < 510
    assert all(lf.data_as_of == "2026-09-30" for lf in res.leaves)
    assert not res.other_flagged


def test_voo_other_row_is_one_small_negative_leaf(world):
    _, lt, _ = world
    res = lt.expand_ticker("VOO")
    other = [lf for lf in res.leaves if lf.kind == "other"]
    assert len(other) == 1 and other[0].weight < 0 and abs(other[0].weight) < 1e-3


def test_voo_cash_sweep_is_cash_not_looked_through(world):
    _, lt, stub = world
    res = lt.expand_ticker("VOO")
    cash = [lf for lf in res.leaves if lf.kind == "cash"]
    assert len(cash) == 1 and cash[0].weight > 0
    assert not [lf for lf in res.leaves if lf.kind == "unresolved_fund"]


def test_bnd_gives_bond_groups_not_sixteen_thousand_rows(world):
    _, lt, _ = world
    res = lt.expand_ticker("BND")
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    bonds = [lf for lf in res.leaves if lf.kind == "bond"]
    assert 0 < len(res.leaves) < 200 and len(bonds) > 10
    types = {lf.bond_type for lf in bonds}
    assert {"Treasury", "Corporate", "Agency MBS", "Muni", "Foreign Government"} <= types
    assert sum(lf.weight for lf in bonds if lf.bond_type == "Treasury") == pytest.approx(
        0.485, abs=0.02
    )


def test_bnd_mortgage_pools_are_labelled_mortgage(world):
    _, lt, _ = world
    res = lt.expand_ticker("BND")
    mbs = [lf for lf in res.leaves if lf.bond_type == "Agency MBS"]
    assert mbs and all(lf.maturity_bucket == "Mortgage" for lf in mbs)
    non_mbs = [lf for lf in res.leaves if lf.kind == "bond" and lf.bond_type == "Treasury"]
    assert {lf.maturity_bucket for lf in non_mbs} <= {"Short", "Intermediate", "Long", "Unknown"}


def test_bnd_short_tba_rows_net_into_other(world):
    _, lt, _ = world
    other = [lf for lf in lt.expand_ticker("BND").leaves if lf.kind == "other"]
    assert len(other) == 1 and other[0].weight < 0


def test_vffvx_resolves_through_its_four_child_funds(world):
    _, lt, _ = world
    res = lt.expand_ticker("VFFVX")
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    # VXUS holds 0.04% of an emerging-markets ETF that has no recorded FIGI answer: it stays a
    # leaf with a warning. The four child funds themselves are all expanded.
    left = [lf for lf in res.leaves if lf.kind == "unresolved_fund"]
    assert sum(lf.weight for lf in left) < 0.001 and all("no SEC series" in w for w in res.warnings)
    assert set(res.sources) == {
        "S000029700", "S000002932", "S000025158", "S000067956", "S000002848",
    }  # fmt: skip
    k = by_kind(res)
    assert k["stock"] + k["tail"] > 0.85 and k["bond"] > 0.05


def test_vffvx_data_as_of_is_per_row_and_children_differ(world):
    _, lt, _ = world
    res = lt.expand_ticker("VFFVX")
    dates = {lf.data_as_of for lf in res.leaves}
    assert {"2026-09-30", "2026-07-31"} <= dates
    assert res.sources["S000002932"] == "2026-07-31" and res.sources["S000025158"] == "2026-09-30"


def test_vffvx_bond_children_give_us_and_international_bonds(world):
    _, lt, _ = world
    regions = {lf.region for lf in lt.expand_ticker("VFFVX").leaves if lf.kind == "bond"}
    assert {"US", "International"} <= regions


def test_unknown_ticker_and_no_filing_return_none(world):
    _, lt, _ = world
    assert lt.expand_ticker("IAU") is None and lt.expand_ticker("SPY") is None


def test_second_expansion_asks_openfigi_for_nothing(world):
    _, lt, stub = world
    lt.expand_ticker("VFFVX")
    before = stub.requests
    lt.expand_ticker("VFFVX")
    assert stub.requests == before


def test_depth_limit_keeps_the_fund_as_a_leaf(world, monkeypatch):
    _, lt, _ = world
    import portfolio_xray.lookthrough as m

    monkeypatch.setattr(m, "MAX_DEPTH", 0)
    lt._memo.clear()
    res = lt.expand_ticker("VFFVX")
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    funds = [lf for lf in res.leaves if lf.kind == "unresolved_fund"]
    assert len(funds) == 4 and any("depth limit" in w for w in res.warnings)
    lt._memo.clear()  # do not leak the depth-0 result into later tests


def test_loop_is_not_followed(world):
    repo, lt, _ = world
    # make VXUS appear as its own child: the path check must stop it
    from portfolio_xray.lookthrough import LookThroughResult

    out = LookThroughResult("S000002932", [])
    row = {"name": "self", "security_id": None, "asset_category": "EC", "issuer_category": "RF"}
    leaves = lt._child(row, 0.5, "2026-07-31", "S000002932", None, 1.0, 0, ("S000002932",), out)
    assert leaves[0].kind == "unresolved_fund" and leaves[0].weight == 0.5


def test_names_to_resolve_picks_95_percent_and_all_child_funds():
    rows = [
        {"line_no": i, "asset_category": "EC", "issuer_category": "CORP", "bucket": "included",
         "weight": w, "cusip": None, "isin": None}
        for i, w in enumerate([0.5, 0.3, 0.1, 0.05, 0.03, 0.02], start=1)
    ] + [
        {"line_no": 9, "asset_category": "EC", "issuer_category": "RF", "bucket": "included",
         "weight": 0.0, "cusip": None, "isin": None}
    ]  # fmt: skip
    got = {r["line_no"] for r in names_to_resolve(rows)}
    assert got == {1, 2, 3, 4, 9}  # 0.5+0.3+0.1+0.05 = 0.95 of 1.0, plus the child fund


def test_weights_normalise_when_a_filing_has_collateral(world):
    repo, lt, _ = world
    from portfolio_xray.sec.nport import parse_nport as parse

    xml = read(FILES["S000029700"]).decode()
    marked = xml.replace(
        "<isCashCollateral>N</isCashCollateral>", "<isCashCollateral>Y</isCashCollateral>", 1
    )
    p = parse(marked.encode())
    p.series_id = "SCOLLATERAL"
    store(repo, p, "acc-collateral")
    repo.replace_funds([("COLLX", "0000000001", "SCOLLATERAL", "C1")])
    lt.tickers._checked = False
    res = lt.expand_ticker("COLLX")
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
