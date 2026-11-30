import json
import random
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.classify.common import Classification, Part
from portfolio_xray.classify.precedence import Classifier
from portfolio_xray.config import Config
from portfolio_xray.db.repo import Repo
from portfolio_xray.exposure import ReconciliationError, allocate, build_snapshot, rows_for
from portfolio_xray.models import Method, Position, Statement
from portfolio_xray.providers.yfinance_provider import YFinanceProvider
from portfolio_xray.snapshots import write_snapshot

RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
ASOF = date(2026, 11, 29)


@pytest.mark.parametrize(
    "total,weights",
    [
        (100, [1 / 3, 1 / 3, 1 / 3]),
        (-100, [1 / 3, 1 / 3, 1 / 3]),
        (1, [0.5, 0.5]),
        (-1, [0.5, 0.5]),
        (0, [0.2, 0.8]),
        (7, [1.0]),
        (-7, [1.0]),
        (10, [0.0, 1.0]),
        (12345678, [0.123, 0.456, 0.421]),
        (999, [0.9999, 0.0001]),
        (5, [0.4, 0.4, 0.1, 0.1]),
    ],
)
def test_allocate_sums_exactly(total, weights):
    out = allocate(total, weights)
    assert sum(out) == total and len(out) == len(weights)
    assert all((v >= 0) == (total >= 0) or v == 0 for v in out)


def test_allocate_is_deterministic_and_gives_extra_cent_to_largest_remainder():
    assert allocate(100, [1 / 3, 1 / 3, 1 / 3]) == [34, 33, 33]
    assert allocate(-100, [1 / 3, 1 / 3, 1 / 3]) == [-34, -33, -33]
    # 2.5 and 7.5: equal remainders, so the extra cent goes to the larger weight
    assert allocate(10, [0.25, 0.75]) == [2, 8]


def test_allocate_normalizes_weights_that_do_not_sum_to_one():
    assert sum(allocate(1000, [0.3, 0.3, 0.3])) == 1000
    assert allocate(1000, [2, 2]) == [500, 500]


def test_allocate_random_never_drifts():
    rnd = random.Random(1)
    for _ in range(2000):
        n = rnd.randint(1, 15)
        w = [rnd.random() ** 3 for _ in range(n)]
        total = rnd.randint(-(10**10), 10**10)
        out = allocate(total, w)
        assert sum(out) == total
        s = sum(w)
        assert all(abs(v - total * x / s) < 1 + 1e-6 for v, x in zip(out, w, strict=True))


def test_allocate_rejects_bad_input():
    with pytest.raises(ValueError):
        allocate(10, [])
    with pytest.raises(ValueError):
        allocate(10, [-1, 2])
    with pytest.raises(ValueError):
        allocate(10, [0, 0])


def part(w, **kw):
    return Part(w, kw.pop("asset_class", "Cash"), Method.FUND_LEVEL, "u", **kw)


def test_rows_for_drops_zero_rows_but_keeps_one():
    p = Position(description="X", market_value=Decimal("0.01"))
    rows = rows_for(p, Classification((part(0.5), part(0.5))), "2026-11-29")
    assert [r["value_cents"] for r in rows] == [1]
    z = Position(description="X", market_value=Decimal("0"))
    rows = rows_for(z, Classification((part(0.5), part(0.5))), None)
    assert [r["value_cents"] for r in rows] == [0]


def test_rows_for_negative_position():
    p = Position(description="MARGIN DEBIT", market_value=Decimal("-26.70"))
    rows = rows_for(p, Classification((part(0.6), part(0.4))), None)
    assert sum(r["value_cents"] for r in rows) == -2670 and all(r["value_cents"] < 0 for r in rows)


def test_rows_for_no_value_gives_no_rows():
    assert (
        rows_for(Position(description="X", market_value=None), Classification((part(1),)), None)
        == []
    )


def env(positions):
    repo = Repo.open(":memory:")
    key = Accounts(repo, FixedSalt()).resolve(
        Statement("fidelity", "fidelity", "Z1", None, None, ASOF, "file", ())
    ).account_key  # fmt: skip
    st = Statement("fidelity", "fidelity", "Z1", None, None, ASOF, "file", tuple(positions))
    res = write_snapshot(repo, key, st, list(positions), Config())
    return repo, res.snapshot_id


def make_classifier():
    return Classifier(YFinanceProvider(RECORDED.get))


def test_build_reconciles_every_position_to_the_cent():
    positions = [
        Position(description="VTI", symbol="VTI", market_value=Decimal("12345.67")),
        Position(description="VXUS", symbol="VXUS", market_value=Decimal("0.07")),
        Position(description="AAPL", symbol="AAPL", market_value=Decimal("999.99")),
        Position(description="PLAN FUND", market_value=Decimal("73260.77")),
        Position(description="DEBIT", market_value=Decimal("-26.70"), flag="non_ordinary"),
        Position(description="VGIT", symbol="VGIT", market_value=Decimal("-100.03")),
    ]
    repo, sid = env(positions)
    res = build_snapshot(repo, sid, make_classifier(), ASOF)
    assert res.failures == [] and repo.reconciliation_failures(sid) == []
    for row in repo.positions_of(sid):
        got = repo.conn.execute(
            "SELECT SUM(value_cents) FROM exposures WHERE position_id = ?", (row["position_id"],)
        ).fetchone()[0]
        assert got == row["market_value_cents"]
    assert [d for _, d in res.unclassified] == ["no symbol; add an override or a proxy"]


def test_build_twice_replaces_rows():
    repo, sid = env([Position(description="VTI", symbol="VTI", market_value=Decimal("100"))])
    a = build_snapshot(repo, sid, make_classifier(), ASOF)
    b = build_snapshot(repo, sid, make_classifier(), ASOF)
    assert a.rows == b.rows
    assert repo.conn.execute("SELECT COUNT(*) FROM exposures").fetchone()[0] == b.rows


def test_position_without_value_is_skipped_not_dropped():
    repo, sid = env(
        [Position(description="A", market_value=None, flag="no_value"),
         Position(description="B", market_value=Decimal(5))]
    )  # fmt: skip
    build_snapshot(repo, sid, make_classifier(), ASOF)
    assert repo.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 2
    assert repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0] == 500


def test_classifier_crash_falls_back_to_unclassified_at_full_value():
    class Boom(Classifier):
        def classify_position(self, p, as_of, _depth=0):
            raise RuntimeError("boom")

    repo, sid = env([Position(description="VTI", symbol="VTI", market_value=Decimal("12.34"))])
    res = build_snapshot(repo, sid, Boom(YFinanceProvider(RECORDED.get)), ASOF)
    assert len(res.failures) == 1
    (row,) = repo.conn.execute("SELECT * FROM exposures").fetchall()
    assert (row["asset_class"], row["method"], row["value_cents"]) == (
        "Unclassified",
        "unclassified",
        1234,
    )


def test_bad_weights_from_a_classifier_are_caught_by_reconciliation_not_lost():
    class Bad(Classifier):
        def classify_position(self, p, as_of, _depth=0):
            return Classification((part(0.0),))  # weights sum to zero: allocate raises

    repo, sid = env([Position(description="X", market_value=Decimal("9.99"))])
    res = build_snapshot(repo, sid, Bad(YFinanceProvider(RECORDED.get)), ASOF)
    assert len(res.failures) == 1
    assert repo.conn.execute("SELECT SUM(value_cents) FROM exposures").fetchone()[0] == 999


def test_reconciliation_check_detects_a_mismatch():
    repo, sid = env([Position(description="X", symbol="VTI", market_value=Decimal("10"))])
    build_snapshot(repo, sid, make_classifier(), ASOF)
    repo.conn.execute("UPDATE exposures SET value_cents = value_cents + 1 WHERE exposure_id = 1")
    assert len(repo.reconciliation_failures(sid)) == 1
    assert ReconciliationError  # raised by build_snapshot on the next call if rows were wrong


def test_exposure_rows_carry_source_holding_and_data_date():
    repo, sid = env([Position(description="APPLE", symbol="AAPL", market_value=Decimal("100"))])
    build_snapshot(repo, sid, make_classifier(), ASOF)
    (row,) = repo.conn.execute("SELECT * FROM exposures").fetchall()
    assert row["source_holding"] == "AAPL" and row["data_as_of"] == "2026-11-29"
    assert row["security_id"] == "TICKER:AAPL" and row["method"] == "heuristic"
    assert repo.get_security("TICKER:AAPL") is not None  # FK target exists


def test_allocate_signed_sums_exactly_with_negative_rows_and_is_fast():
    import random
    import time

    from portfolio_xray.exposure import allocate_signed

    rng = random.Random(3)
    for _ in range(200):
        n = rng.randint(1, 30)
        w = [rng.random() for _ in range(n)]
        w.append(-rng.random() * 0.01)  # a netted Other row
        total = rng.randint(-(10**9), 10**9)
        if sum(w) <= 0:
            continue
        out = allocate_signed(total, w)
        assert sum(out) == total
    big = [1.0 / 5000] * 5000 + [-0.0003]
    t = time.perf_counter()
    assert sum(allocate_signed(123456789, big)) == 123456789
    assert time.perf_counter() - t < 1.0
    assert allocate_signed(100, [0.5, 0.5, -0.0]) == [50, 50, 0]
    with pytest.raises(ValueError):
        allocate_signed(10, [])
    with pytest.raises(ValueError):
        allocate_signed(10, [-0.5, 0.1])
