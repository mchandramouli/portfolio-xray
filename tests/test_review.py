from datetime import date
from decimal import Decimal

import pytest

from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config
from portfolio_xray.db.repo import Repo
from portfolio_xray.models import Position, Statement
from portfolio_xray.review import NO_VALUE, NON_ORDINARY, NON_USD, queue_rows, screen
from portfolio_xray.snapshots import write_snapshot


def P(desc, value, **kw):
    return Position(description=desc, market_value=None if value is None else Decimal(value), **kw)


def S(*positions, reasons=()):
    return Statement(
        institution="fidelity", source_id="fidelity", account_id="Z1", label_hint=None,
        account_type_hint=None, statement_date=date(2026, 11, 1), date_source="file",
        positions=tuple(positions), incomplete_reasons=tuple(reasons),
    )  # fmt: skip


def test_ordinary_rows_pass_untouched():
    r = screen(S(P("VANGUARD TOTAL STOCK", "100", symbol="VTI"), P("CASH", "5")))
    assert not r.incomplete and r.reasons == () and all(p.flag is None for p in r.positions)


def test_no_value_row_is_kept_flagged_and_marks_incomplete():
    r = screen(S(P("A", "1"), P("BROKEN ROW", None)))
    assert len(r.positions) == 2 and r.incomplete
    assert r.positions[1].flag == NO_VALUE and "BROKEN ROW" in r.reasons[0]


@pytest.mark.parametrize(
    "p",
    [
        P("MARGIN DEBIT BALANCE", "-5000"),
        P("SOMETHING", "-26.70"),
        P("TSLA", "10", quantity=Decimal(-5)),
        P("PENDING ACTIVITY", "100"),
        P("AAPL 12/19/2026 250 CALL", "300"),
        P("SPY CALL 12/19/26", "300"),
        P("AAPL 261218C00250000", "300"),
        P("OPTION CONTRACT", "300"),
        P("X", "300", raw={"section": "Options"}),
    ],
)
def test_non_ordinary_rows_kept_at_reported_value(p):
    r = screen(S(p))
    (out,) = r.positions
    assert out.flag == NON_ORDINARY and out.market_value == p.market_value
    assert not r.incomplete  # kept in Other and queued; the snapshot is still complete


@pytest.mark.parametrize(
    "d", ["CALL OPTIONS FUND", "PUTNAM INVESTMENTS", "OPTIMUM FUND", "PENDLETON"]
)
def test_ordinary_names_are_not_mistaken_for_options(d):
    assert screen(S(P(d, "10"))).positions[0].flag is None


def test_non_usd_is_held_not_converted_and_not_totalled():
    r = screen(S(P("A", "10"), P("TOYOTA", "1000", currency="JPY")))
    toyota = r.positions[1]
    assert toyota.flag == NON_USD and toyota.market_value is None
    assert toyota.raw["foreign_market_value"] == "1000" and toyota.raw["currency"] == "JPY"
    assert r.incomplete and "JPY" in r.reasons[0]
    from portfolio_xray.review import total_usd

    assert total_usd(r.positions) == Decimal(10)


def test_reasons_from_the_plugin_carry_through():
    r = screen(S(P("A", "1"), reasons=("section 'ETFs': parsed 1, file says 2",)))
    assert r.incomplete and r.reasons == ("section 'ETFs': parsed 1, file says 2",)


def test_screen_never_drops_a_row():
    rows = [P("A", "1"), P("B", None), P("C", "-3"), P("D", "4", currency="EUR")]
    assert len(screen(S(*rows)).positions) == 4


def test_queue_rows_once_per_row_and_snapshot_incomplete():
    repo = Repo.open(":memory:")
    key = Accounts(repo, FixedSalt()).resolve(S()).account_key
    st = S(P("A", "1"), P("B", None), P("C", "-3"), P("D", "4", currency="EUR"))
    sc = screen(st)
    res = write_snapshot(repo, key, st, list(sc.positions), Config(), incomplete=sc.incomplete)
    assert res.status == "incomplete"
    assert queue_rows(repo, res.snapshot_id, res.position_ids, sc.positions) == 3
    assert queue_rows(repo, res.snapshot_id, res.position_ids, sc.positions) == 0  # idempotent
    kinds = sorted(
        r["kind"] for r in repo.list_review_items() if r["kind"] != "unknown_account_type"
    )
    assert kinds == ["non_ordinary_row", "non_usd", "row_no_value"]
    rows = {r["description"]: r for r in repo.positions_of(res.snapshot_id)}
    assert rows["B"]["market_value_cents"] is None and rows["B"]["flag"] == "no_value"
    assert rows["D"]["market_value_cents"] is None and rows["D"]["currency"] == "EUR"
    assert rows["C"]["market_value_cents"] == -300 and rows["C"]["flag"] == "non_ordinary"
    assert repo.snapshot_stats(res.snapshot_id) == (4, 100 - 300)
