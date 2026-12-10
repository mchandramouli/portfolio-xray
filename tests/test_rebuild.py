"""exposure rows with look-through, and `portfolio rebuild`. Offline."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from engine_helpers import free_port, offline_ctx
from p2world import build_world
from portfolio_xray import cli
from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.classifying import rebuild_all
from portfolio_xray.config import Config
from portfolio_xray.importer import import_file

B = Path(__file__).parent / "fixtures/brokers"
WF = B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls"
WS = B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"


@pytest.fixture()
def world():
    return build_world()


def imported(world, *files):
    repo, clf, _ = world
    accounts = Accounts(repo, FixedSalt("t"), Config())
    for f in files:
        rep = import_file(repo, accounts, clf, f)
        assert rep.status == "imported", rep
    return repo, clf


def methods(repo):
    return {
        r["method"]: r["c"]
        for r in repo.conn.execute(
            "SELECT method, SUM(value_cents) c FROM exposures GROUP BY method"
        )
    }


def test_every_position_reconciles_to_the_cent_with_look_through(world):
    repo, _ = imported(world, WF)
    sid = repo.conn.execute("SELECT snapshot_id FROM snapshots").fetchone()[0]
    assert repo.reconciliation_failures(sid) == []
    assert repo.snapshot_stats(sid)[1] == 22849313
    total = repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    assert total == 22849313  # exposure rows equal the statement total, to the cent
    m = methods(repo)
    assert m.get("lookthrough", 0) > 0 and m["lookthrough"] > 0.3 * total  # VTI and VXUS


def test_negative_other_rows_are_kept_and_the_position_still_reconciles(world):
    repo, _ = imported(world, WF)
    neg = repo.conn.execute(
        "SELECT COUNT(*) FROM exposures WHERE value_cents < 0 AND asset_class = 'Other'"
    ).fetchone()[0]
    assert neg >= 1
    assert (
        repo.conn.execute("SELECT COUNT(*) FROM exposures WHERE value_cents = 0").fetchone()[0] == 0
    )


def test_long_tail_is_grouped_per_country_not_one_row_per_name(world):
    repo, _ = imported(world, WF)
    tails = repo.conn.execute(
        "SELECT underlying_name, method, security_id FROM exposures "
        "WHERE underlying_name LIKE 'Other (%names)'"
    ).fetchall()
    assert tails and all(r["method"] == "fund_level" and r["security_id"] is None for r in tails)
    n_rows = repo.conn.execute("SELECT COUNT(*) FROM exposures").fetchone()[0]
    assert n_rows < 6000  # VXUS alone is 8,868 filing rows


def test_rows_carry_the_filing_date_not_the_statement_date(world):
    repo, _ = imported(world, WF)
    dates = {
        r[0]
        for r in repo.conn.execute(
            "SELECT DISTINCT data_as_of FROM exposures WHERE method = 'lookthrough'"
        )
    }
    assert {"2026-09-30", "2026-07-31"} <= dates and "2026-11-27" not in dates


def test_fund_with_no_filing_falls_back_to_fund_level(world):
    repo, _ = imported(world, WF)
    sgov = repo.conn.execute(
        "SELECT DISTINCT method FROM exposures WHERE source_holding = 'SGOV'"
    ).fetchall()
    assert {r[0] for r in sgov} == {"fund_level"}


def test_rebuild_recomputes_stored_snapshots_and_keeps_totals(world):
    repo, clf = imported(world, WF)
    before = repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    repo.conn.execute("DELETE FROM exposures")  # lose them, then rebuild from positions
    repo.conn.commit()
    res = rebuild_all(repo, clf)
    assert res["snapshots"] == 1 and res["rows"] > 100
    after = repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    assert after == before
    sid = repo.conn.execute("SELECT snapshot_id FROM snapshots").fetchone()[0]
    assert repo.reconciliation_failures(sid) == []


def test_rebuild_also_covers_an_older_snapshot_and_leaves_the_current_view_alone(world, tmp_path):
    repo, clf, _ = world
    accounts = Accounts(repo, FixedSalt("t"), Config())
    older = tmp_path / "WFA_Portfolio_Positions_100126_0900.xls"
    shutil.copy(WF, older)
    # same content as the current file but dated earlier: --as-of makes it a second snapshot
    import_file(repo, accounts, clf, WF)
    import_file(
        repo, accounts, clf, older, as_of=__import__("datetime").date(2026, 10, 1), force=True
    )
    assert repo.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2
    current = [r["snapshot_id"] for r in repo.current_snapshots()]
    assert len(current) == 1
    repo.conn.execute("DELETE FROM exposures")
    repo.conn.commit()
    res = rebuild_all(repo, clf)
    assert res["snapshots"] == 2
    for r in repo.conn.execute("SELECT snapshot_id FROM snapshots"):
        assert repo.reconciliation_failures(r[0]) == []
        n = repo.conn.execute(
            "SELECT COUNT(*) FROM exposures WHERE snapshot_id = ?", (r[0],)
        ).fetchone()[0]
        assert n > 0
    # review items exist for the current snapshot only
    refs = repo.conn.execute(
        "SELECT json_extract(ref, '$.snapshot') FROM review_items "
        "WHERE kind = 'unclassified' AND status = 'open'"
    ).fetchall()
    assert all(r[0] in current for r in refs)


def test_rebuild_uses_the_filing_nearest_the_statement_date(world, tmp_path):
    """A snapshot dated before the newest VOO filing uses the older one when it is stored."""
    repo, clf, _ = world
    from p2world import read
    from portfolio_xray.sec.nport import parse_nport, store

    xml = read(Path(__file__).parent / "fixtures/nport/VOO_S000002839_2026-09-30.xml").decode()
    older = parse_nport(xml.replace("2026-09-30", "2026-06-30").encode())
    store(repo, older, "acc-voo-june")
    from datetime import date
    from decimal import Decimal

    from portfolio_xray.models import Position

    p = Position(description="VOO", symbol="VOO", market_value=Decimal(1000))
    jul = {x.data_as_of for x in clf.classify_position(p, date(2026, 8, 15)).parts if x.data_as_of}
    nov = {x.data_as_of for x in clf.classify_position(p, date(2026, 11, 29)).parts if x.data_as_of}
    assert jul == {"2026-06-30"} and nov == {"2026-09-30"}


def test_cli_rebuild_command(world, tmp_path, monkeypatch):
    from portfolio_xray.db.repo import Repo

    root = tmp_path / "d"
    ctx = cli.make_context(root, FixedSalt("t"), lambda t: None)
    monkeypatch.setattr(cli, "_make_ctx", offline_ctx)
    monkeypatch.setenv("PORTFOLIO_ENGINE_PORT", str(free_port()))
    r = CliRunner().invoke(cli.app, ["rebuild", "--data-dir", str(root)])
    assert r.exit_code == 0, r.output
    assert "rebuilt 0 snapshot(s)" in r.output
    assert isinstance(ctx.repo, Repo)
