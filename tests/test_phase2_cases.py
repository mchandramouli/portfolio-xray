"""Cases the spike did not cover (task 2.11): a derivatives-heavy fund, lending collateral, a fund
with no filing. Offline.

- PCRIX (PIMCO Commodity Real Return Strategy): 1,129 rows, 724 of them derivatives; real filing.
- Lending collateral: no filing among ~60 sampled reports a cash-collateral row, so the fixture
  is SYNTHETIC: the VFFVX filing with its liquidity-fund row marked as cash collateral, under a
  made-up series ID (see the comment inside the file). The parser logic is the same either way.
- SPY: a unit investment trust, not in the SEC fund file, so there is no filing.
"""

import gzip
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from p2world import build_world, filings
from portfolio_xray.exposure import rows_for
from portfolio_xray.models import Method, Position
from portfolio_xray.sec.nport import parse_nport

FIX = Path(__file__).parent / "fixtures" / "nport"
ASOF = date(2026, 11, 29)


@pytest.fixture(scope="module")
def world():
    return build_world()


def pos(symbol, value="100000"):
    return Position(description=symbol, market_value=Decimal(value), symbol=symbol)


# --- derivatives-heavy fund ------------------------------------------------------------------
def test_the_filing_has_mostly_derivative_rows_and_more_than_ten_percent_other():
    p = parse_nport(gzip.decompress(next(FIX.glob("PCRIX_*.xml.gz")).read_bytes()))
    other = [h for h in p.holdings if h["bucket"] == "other"]
    assert len(other) > 0.6 * len(p.holdings)
    assert p.other_weight == pytest.approx(-0.169, abs=0.01)
    assert p.other_flagged  # |other| > 10%


def test_pcrix_flag_fires_and_the_rows_still_reconcile(world):
    repo, clf, _ = world
    clf.flagged.clear()
    # PCRIX's provider category is "Commodities Broad Basket" (Alternatives): never looked
    # through. A bond-fund proxy for the same filing shows the flag; so does direct expansion.
    res = clf.lookthrough.expand_ticker("PCRIX", ASOF)
    assert res is not None and res.other_flagged == ["S000009708"]
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    other = [lf for lf in res.leaves if lf.kind == "other"]
    assert len(other) == 1 and other[0].weight == pytest.approx(-0.169, abs=0.01)


def test_classifier_records_the_flagged_fund(world):
    """Calls the look-through step directly: PCRIX is Alternatives, so `classify_position`
    never expands it, and the flag is about funds that are expanded."""
    _, clf, _ = world
    clf.flagged.clear()
    fund = clf.provider.fund("PCRIX")
    c = clf._lookthrough(pos("PCRIX"), "PCRIX", fund, ASOF)
    assert c is not None and clf.flagged == {"PCRIX"}
    clf.flagged.clear()
    clf._lookthrough(pos("VOO"), "VOO", clf.provider.fund("VOO"), ASOF)
    assert clf.flagged == set()  # VOO's Other share is tiny


def test_alternatives_fund_is_one_fund_level_row_not_looked_through(world):
    _, clf, _ = world
    c = clf.classify_position(pos("PCRIX"), ASOF)
    assert len(c.parts) == 1 and c.parts[0].asset_class == "Alternatives"
    assert c.parts[0].method == Method.FUND_LEVEL and c.parts[0].alt_type == "Commodities"
    d = clf.classify_position(pos("DBMF"), ASOF)
    assert d.parts[0].alt_type == "Managed Futures" and len(d.parts) == 1


def test_negative_other_value_reconciles_to_the_cent(world):
    _, clf, _ = world
    res = clf.lookthrough.expand_ticker("PCRIX", ASOF)
    from portfolio_xray.classify.common import Classification

    parts = clf.leaf_classifier.parts(res, None, "PCRIX", None)
    p = pos("PCRIX", "98765.43")
    rows = rows_for(p, Classification(tuple(parts)), "2026-11-29")
    assert sum(r["value_cents"] for r in rows) == 9876543
    assert any(r["value_cents"] < 0 and r["asset_class"] == "Other" for r in rows)


# --- lending collateral ----------------------------------------------------------------------
def test_collateral_row_is_excluded_from_the_weights():
    xml = (FIX / "SYNTH-COLLATERAL_S999000001_2026-09-30.xml").read_bytes()
    p = parse_nport(xml)
    col = [h for h in p.holdings if h["bucket"] == "lending_collateral"]
    assert len(col) == 1 and col[0]["weight"] is None
    kept = [h["weight"] for h in p.holdings if h["bucket"] != "lending_collateral"]
    assert sum(kept) == pytest.approx(1.0, abs=1e-12)
    real = parse_nport((FIX / "VFFVX_S000029700_2026-09-30.xml").read_bytes())
    assert len(p.holdings) == len(real.holdings)  # same rows, one now excluded
    cash_w = sum(h["weight"] for h in real.holdings if h["asset_category"] == "STIV")
    cash_w_syn = sum(h["weight"] or 0 for h in p.holdings if h["asset_category"] == "STIV")
    assert cash_w > 0 and cash_w_syn == 0  # the collateral row no longer counts as cash


def test_collateral_never_reaches_the_exposure_rows(world):
    _, clf, _ = world
    res = clf.lookthrough.expand_ticker("SYNTHC", ASOF)
    assert res.total_weight == pytest.approx(1.0, abs=1e-12)
    # the fund's own liquidity-fund row is gone; cash held by its child funds still counts
    assert not [lf for lf in res.leaves if lf.kind == "cash" and lf.series_id == "S999000001"]
    assert "Market Liquidity" not in " ".join(lf.name for lf in res.leaves)


# --- a fund with no filing -------------------------------------------------------------------
def test_spy_is_not_in_the_sec_file_and_falls_back_to_fund_level(world):
    _, clf, _ = world
    assert clf.lookthrough.expand_ticker("SPY", ASOF) is None
    c = clf.classify_position(pos("SPY"), ASOF)
    assert {p.method for p in c.parts} == {Method.FUND_LEVEL}
    assert sum(p.weight for p in c.parts) == pytest.approx(1.0)
    assert c.parts[0].asset_class == "US Equity"
    assert c.review_reason is None


def test_a_fund_in_the_sec_file_but_with_no_stored_filing_falls_back_too(world):
    repo, clf, _ = world
    # SGOV is in the SEC file and the recorded provider answers, but no filing is stored and the
    # replay client has no feed for it: the lookup fails and the position stays at fund level.
    rows = [
        (r["fund_ticker"], r["cik"], r["series_id"], r["class_id"])
        for r in repo.conn.execute("SELECT * FROM funds")
    ]
    repo.replace_funds([*rows, ("SGOV", "0000000001", "S0NOFILING", "C1")])
    clf.lookthrough.tickers._checked = False
    c = clf.classify_position(pos("SGOV"), ASOF)
    assert c.parts and {p.method for p in c.parts} == {Method.FUND_LEVEL}
    assert any("look-through failed" in n for n in clf.lookthrough_notes)


def test_every_recorded_filing_is_loaded_by_the_shared_world():
    names = {p.name.split("_")[1] for p in FIX.glob("*") if p.name.split("_")[1][:1] == "S"}
    assert names <= set(filings())


def test_cold_start_reports_progress_for_identifier_lookups(tmp_path):
    """Progress callbacks fire while a first import resolves names through OpenFIGI."""
    from p2world import build_world as bw

    repo, clf, _ = bw(reference=True)
    # forget the VXUS names so the lookup has to run again
    repo.conn.execute("DELETE FROM identifier_map")
    repo.conn.execute("UPDATE fund_holdings SET security_id = NULL")
    repo.conn.commit()
    clf.lookthrough._memo.clear()
    seen = []
    clf.lookthrough.progress = lambda stage, i, n: seen.append((stage, i, n))
    clf.progress = lambda stage, i, n: seen.append((stage, i, n))
    clf.classify_position(pos("VXUS"), ASOF)
    stages = {s for s, _, _ in seen}
    assert any("identifiers" in s for s in stages)
    done = [(i, n) for s, i, n in seen if "identifiers" in s]
    assert done and done[-1][0] == done[-1][1]  # ends at 100%


def test_reference_sets_are_built_on_first_use_when_missing():
    """A normal import has no sets yet: the classifier builds them once, with progress."""
    from p2world import build_world as bw

    repo, clf, _ = bw(reference=False)
    assert repo.reference_set_names() == {}
    built, seen = [], []
    clf.reference_builder = lambda cb: (
        built.append(1) or repo.replace_reference_set("us", {"BBG_X": "2026-09-30"})
    )
    clf.progress = lambda *a: seen.append(a)
    clf.classify_position(pos("VOO"), ASOF)
    clf.classify_position(pos("VTI"), ASOF)
    assert built == [1]  # once, not once per fund
    assert clf.reference.has_sets


def test_reference_build_failure_falls_back_instead_of_failing_the_import():
    from p2world import build_world as bw

    repo, clf, _ = bw(reference=False)

    def boom(cb):
        raise RuntimeError("network down")

    clf.reference_builder = boom
    c = clf.classify_position(pos("VOO"), ASOF)
    assert c.parts and any("reference sets not built" in n for n in clf.lookthrough_notes)
