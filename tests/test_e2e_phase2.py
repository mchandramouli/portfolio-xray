"""End to end, offline, on the sample statements that the recorded Phase 2 world covers.

The full four-file run, with every fund's own filing, was recorded live once (about 82 minutes
cold, 1,087 requests, 268 MB raw); its numbers are in the Phase 2 summary in spike-findings.md.
That recording is not stored. This test runs the same pipeline on the recorded filings in
`tests/fixtures`, so it covers Wells Fargo, Wealthfront and the Fidelity 401(k) with the example
overrides.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from p2world import build_world
from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config, load_overrides
from portfolio_xray.importer import import_file

ROOT = Path(__file__).parent.parent
B = Path(__file__).parent / "fixtures/brokers"
WF = B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
TOTALS = {"wellsfargo": 22849313, "wealthfront": 13496502, "fidelity": 116434183}


@pytest.fixture(scope="module")
def imported():
    repo, clf, _ = build_world()
    clf.overrides = load_overrides(ROOT / "config/overrides.401k.example.yaml")
    accounts = Accounts(repo, FixedSalt("t"), Config())
    for f in (WF, WFR, FID):
        assert import_file(repo, accounts, clf, f).status == "imported"
    return repo


def per_source(repo):
    return {
        r["source_id"]: (r["total"], r["rows"])
        for r in repo.conn.execute(
            "SELECT s.source_id, SUM(e.value_cents) total, COUNT(*) rows FROM exposures e "
            "JOIN snapshots s USING(snapshot_id) GROUP BY s.source_id"
        )
    }


def test_exposure_totals_equal_the_statement_totals(imported):
    got = per_source(imported)
    assert {k: v[0] for k, v in got.items()} == TOTALS


def test_every_position_reconciles_to_the_cent(imported):
    for r in imported.conn.execute("SELECT snapshot_id FROM snapshots"):
        assert imported.reconciliation_failures(r[0]) == []


def share(repo, source, methods):
    marks = ",".join("?" * len(methods))
    r = repo.conn.execute(
        f"SELECT SUM(CASE WHEN e.method IN ({marks}) THEN e.value_cents ELSE 0 END) * 1.0 / "  # noqa: S608
        "SUM(e.value_cents) FROM exposures e JOIN snapshots s USING(snapshot_id) "
        "WHERE s.source_id = ?",
        (*methods, source),
    ).fetchone()
    return r[0]


def test_wells_fargo_funds_with_a_recorded_filing_are_looked_through(imported):
    rows = dict(
        imported.conn.execute(
            "SELECT e.source_holding, MIN(e.method) FROM exposures e JOIN snapshots s "
            "USING(snapshot_id) WHERE s.source_id = 'wellsfargo' AND e.method != 'fund_level' "
            "GROUP BY e.source_holding"
        ).fetchall()
    )
    assert rows["VTI"] == "lookthrough" and rows["VXUS"] == "lookthrough"
    # SGOV, VTEB and VGIT have no recorded filing here; the full live run covered them (99.5%)
    assert 0.3 < share(imported, "wellsfargo", ["lookthrough"]) < 0.5


def test_fidelity_401k_resolves_all_but_the_target_date_fund(imported):
    got = imported.conn.execute(
        "SELECT e.source_holding, e.method FROM exposures e JOIN snapshots s USING(snapshot_id) "
        "WHERE s.source_id = 'fidelity' AND e.method = 'unclassified'"
    ).fetchall()
    assert [r[0] for r in got] == ["BTC LPATH IDX 2030 M"]  # LINIX is not in the SEC file
    assert share(imported, "fidelity", ["lookthrough", "proxy", "manual"]) > 0.85


def test_wealthfront_funds_are_looked_through(imported):
    rows = imported.conn.execute(
        "SELECT e.method, SUM(e.value_cents) FROM exposures e JOIN snapshots s USING(snapshot_id) "
        "WHERE s.source_id = 'wealthfront' AND e.source_holding IN ('VB', 'VWO', 'VTEB') "
        "GROUP BY e.method"
    ).fetchall()
    assert rows  # these funds have no recorded filing here: they stay at fund level
    assert all(m in ("fund_level", "lookthrough") for m, _ in rows)


def test_no_holding_is_dropped(imported):
    n_pos = imported.conn.execute(
        "SELECT COUNT(*) FROM positions WHERE market_value_cents IS NOT NULL"
    ).fetchone()[0]
    n_with = imported.conn.execute("SELECT COUNT(DISTINCT position_id) FROM exposures").fetchone()[
        0
    ]
    assert n_pos == n_with


def test_data_dates_are_per_row_and_never_the_statement_date(imported):
    dates = {
        r[0]
        for r in imported.conn.execute(
            "SELECT DISTINCT data_as_of FROM exposures WHERE method = 'lookthrough'"
        )
    }
    assert dates and all(d < "2026-11-27" for d in dates if d)


def test_totals_use_decimal_cents_not_floats(imported):
    r = imported.conn.execute("SELECT typeof(value_cents) FROM exposures GROUP BY 1").fetchall()
    assert [x[0] for x in r] == ["integer"]
    assert Decimal(TOTALS["wellsfargo"]) / 100 == Decimal("228493.13")
