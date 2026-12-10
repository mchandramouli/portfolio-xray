import json
from datetime import date
from decimal import Decimal

import pytest

from portfolio_xray.accounts import Accounts, FixedSalt
from portfolio_xray.config import Config
from portfolio_xray.db.repo import Repo
from portfolio_xray.models import Position, Statement
from portfolio_xray.snapshots import (
    confirm_held,
    drop_exceeds,
    reject_held,
    resolve_date,
    write_snapshot,
)


def P(sym, value, qty="1", cost=None):
    return Position(
        description=sym, symbol=sym, market_value=Decimal(value), quantity=Decimal(qty),
        cost_basis=None if cost is None else Decimal(cost),
    )  # fmt: skip


def S(positions, d=date(2026, 11, 1), cash=True):
    return Statement(
        institution="fidelity", source_id="fidelity", account_id="Z1", label_hint=None,
        account_type_hint=None, statement_date=d, date_source="file" if d else "none",
        positions=tuple(positions), cash_included=cash,
    )  # fmt: skip


@pytest.fixture
def env():
    repo = Repo.open(":memory:")
    key = Accounts(repo, FixedSalt()).resolve(S([])).account_key
    return repo, key, Config()


def put(env, positions, d=date(2026, 11, 1), **kw):
    repo, key, cfg = env
    st = S(positions, d)
    return write_snapshot(repo, key, st, list(st.positions), cfg, **kw)


def current(repo):
    return {r["symbol"]: r["market_value_cents"] for r in repo.current_positions()}


def test_positions_written_with_cents_and_text_decimals(env):
    r = put(env, [P("VTI", "1234.565", qty="2.50000000", cost="1000.005")])
    (row,) = env[0].positions_of(r.snapshot_id)
    assert row["market_value_cents"] == 123457 and row["cost_basis_cents"] == 100001
    assert row["quantity"] == "2.50000000" and row["currency"] == "USD"


def test_sold_position_disappears(env):
    five = [P(c, "100") for c in "ABCDE"]
    put(env, five, d=date(2026, 10, 1))
    put(env, [P("A", "110"), *five[1:4]], d=date(2026, 11, 1))  # E sold: 20% fewer, allowed
    assert current(env[0]) == {"A": 11000, "B": 10000, "C": 10000, "D": 10000}


def test_values_are_never_added_across_snapshots(env):
    put(env, [P("VTI", "100", qty="1")], d=date(2026, 10, 1))
    put(env, [P("VTI", "100", qty="1")], d=date(2026, 11, 1))
    assert current(env[0]) == {"VTI": 10000}  # not 20000


def test_older_statement_does_not_replace_current_view(env):
    put(env, [P("NEW", "100")], d=date(2026, 11, 1))
    put(env, [P("OLD", "100")], d=date(2026, 9, 1))  # imported later, dated earlier
    assert current(env[0]) == {"NEW": 10000}
    assert len(env[0].list_snapshots(env[1])) == 2  # history kept


def test_same_date_import_replaces(env):
    a = put(env, [P("VTI", "100")])
    b = put(env, [P("VXUS", "70")])
    assert b.replaced and not a.replaced
    assert len(env[0].list_snapshots(env[1])) == 1 and current(env[0]) == {"VXUS": 7000}
    assert env[0].conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 1


def test_sharp_drop_is_held_for_review_and_current_view_unchanged(env):
    put(env, [P("A", "100"), P("B", "100"), P("C", "100"), P("D", "100")], d=date(2026, 10, 1))
    r = put(env, [P("A", "100")], d=date(2026, 11, 1))
    assert r.status == "held" and "position count fell from 4 to 1" in r.note
    assert current(env[0]) == {"A": 10000, "B": 10000, "C": 10000, "D": 10000}
    (item,) = env[0].list_review_items("open", "drop_guard")
    assert str(r.snapshot_id) in item["ref"]


def test_value_drop_alone_triggers_guard(env):
    put(env, [P("A", "1000"), P("B", "1000")], d=date(2026, 10, 1))
    r = put(env, [P("A", "100"), P("B", "100")], d=date(2026, 11, 1))
    assert r.status == "held" and "total value fell" in r.note


def test_drop_at_exactly_threshold_is_not_held(env):
    put(env, [P("A", "100"), P("B", "100"), P("C", "100"), P("D", "100")], d=date(2026, 10, 1))
    r = put(env, [P("A", "100"), P("B", "100"), P("C", "100")], d=date(2026, 11, 1))
    assert r.status == "active"  # a 25% drop is allowed; more is held
    assert drop_exceeds((4, 400), (3, 300), 25.0) is None
    assert drop_exceeds((100, 100), (74, 100), 25.0)


def test_growth_and_first_snapshot_never_held(env):
    assert put(env, [P("A", "1")], d=date(2026, 10, 1)).status == "active"
    assert put(env, [P("A", "1000"), P("B", "5")], d=date(2026, 11, 1)).status == "active"


def test_confirm_and_reject_held(env):
    repo = env[0]
    put(env, [P("A", "100"), P("B", "100")], d=date(2026, 10, 1))
    held = put(env, [P("A", "10")], d=date(2026, 11, 1))
    confirm_held(repo, held.snapshot_id)
    assert current(repo) == {"A": 1000} and repo.list_review_items("open", "drop_guard") == []
    held2 = put(env, [], d=date(2026, 12, 1))
    assert held2.status == "held"
    reject_held(repo, held2.snapshot_id)
    assert current(repo) == {"A": 1000} and repo.get_snapshot(held2.snapshot_id) is None
    with pytest.raises(LookupError):
        confirm_held(repo, held2.snapshot_id)


def test_drop_guard_threshold_is_configurable(env):
    repo, key, _ = env
    cfg = Config(drop_guard_pct=60.0)
    st = S([P("A", "100"), P("B", "100")], date(2026, 10, 1))
    write_snapshot(repo, key, st, list(st.positions), cfg)
    st = S([P("A", "100")], date(2026, 11, 1))
    assert write_snapshot(repo, key, st, list(st.positions), cfg).status == "active"


def test_cash_not_included_flag_is_stored(env):
    r = put(
        env,
        [P("A", "1")],
        d=date(2026, 11, 2),
    )
    assert env[0].get_snapshot(r.snapshot_id)["cash_included"] == 1
    repo, key, cfg = env
    st = S([P("A", "1")], date(2026, 11, 3), cash=False)
    r = write_snapshot(repo, key, st, list(st.positions), cfg)
    assert repo.get_snapshot(r.snapshot_id)["cash_included"] == 0


def test_incomplete_flag(env):
    r = put(env, [P("A", "1")], incomplete=True)
    assert r.status == "incomplete"
    assert current(env[0]) == {"A": 100}  # incomplete snapshots still show, flagged


def test_date_resolution_order():
    dated, undated = S([], date(2026, 11, 1)), S([], None)
    assert resolve_date(dated) == (date(2026, 11, 1), "file")
    assert resolve_date(dated, as_of=date(2026, 1, 1)) == (date(2026, 1, 1), "override")
    assert resolve_date(undated, mtime=date(2026, 5, 5)) == (date(2026, 5, 5), "mtime")
    assert resolve_date(undated, as_of=date(2026, 1, 2), mtime=date(2026, 5, 5))[1] == "override"
    with pytest.raises(ValueError):
        resolve_date(undated)


def test_failed_replace_keeps_the_old_snapshot(env):
    repo, key, cfg = env
    put(env, [P("A", "100")])
    bad = Position.__new__(Position)  # lacks every field, so the writer fails mid-way
    with pytest.raises(AttributeError):
        write_snapshot(repo, key, S([P("B", "5")]), [bad], cfg)
    assert current(repo) == {"A": 10000}
    assert len(repo.list_snapshots(key)) == 1


def _snapshot_items(repo):
    refs = [json.loads(r["ref"]) for r in repo.list_review_items("open")]
    return [r["snapshot"] for r in refs if "snapshot" in r]


def _dangling(repo):
    return [
        r["kind"]
        for r in repo.list_review_items("open")
        if "snapshot" in r["ref"] and repo.get_snapshot(json.loads(r["ref"])["snapshot"]) is None
    ]


def test_same_date_reimport_closes_review_items_of_the_replaced_snapshot(env):
    repo = env[0]
    first = put(env, [P("A", "100")])
    for kind in ("unclassified", "non_ordinary_row"):
        repo.add_review_item(
            kind, {"snapshot": first.snapshot_id, "position": first.position_ids[0]}
        )
    other = put(env, [P("B", "5")], d=date(2026, 10, 1))
    repo.add_review_item("unclassified", {"snapshot": other.snapshot_id, "position": 1})
    put(env, [P("A", "100")])  # same date: replaces
    assert repo.get_snapshot(first.snapshot_id) is None
    assert _dangling(repo) == []
    assert _snapshot_items(repo) == [other.snapshot_id]


def test_rejecting_a_held_snapshot_closes_all_its_items(env):
    repo = env[0]
    put(env, [P("A", "100"), P("B", "100")], d=date(2026, 10, 1))
    held = put(env, [P("A", "10")], d=date(2026, 11, 1))
    repo.add_review_item("unclassified", {"snapshot": held.snapshot_id, "position": 1})
    reject_held(repo, held.snapshot_id)
    assert _snapshot_items(repo) == [] and _dangling(repo) == []
