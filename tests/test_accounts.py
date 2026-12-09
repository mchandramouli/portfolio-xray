import json
from datetime import date
from decimal import Decimal

import pytest

from portfolio_xray.accounts import (
    Accounts,
    FixedSalt,
    NeedsName,
    SourceConflict,
    account_key,
    make_label,
)
from portfolio_xray.config import Config
from portfolio_xray.db.repo import Repo
from portfolio_xray.models import Position, Statement


def stmt(inst="fidelity", acct="Z1234567", source=None, hint=None, name=None, d=date(2026, 11, 29)):
    return Statement(
        institution=inst, source_id=source or inst, account_id=acct, label_hint=name,
        account_type_hint=hint, statement_date=d, date_source="file",
        positions=(Position(description="X", market_value=Decimal(1)),),
    )  # fmt: skip


@pytest.fixture
def acc():
    return Accounts(Repo.open(":memory:"), FixedSalt("s1"), Config())


def kinds(acc, kind):
    return [json.loads(r["ref"]) for r in acc.repo.list_review_items("open", kind)]


def test_key_is_salted_stable_and_formatting_insensitive():
    a = account_key("s", "Fidelity", "Z123-4567")
    assert a == account_key("s", "fidelity", "z1234567")
    assert a != account_key("other", "fidelity", "Z1234567")
    assert a != account_key("s", "wealthscape", "Z1234567")
    assert "1234567" not in a


def test_clear_number_never_stored(acc):
    acc.resolve(stmt(acct="Z1234567"))
    dump = " ".join(
        str(tuple(r))
        for t in ("accounts", "review_items")
        for r in acc.repo.conn.execute(f"SELECT * FROM {t}")
    )
    assert "Z1234567" not in dump and "1234567" not in dump
    assert acc.repo.list_accounts()[0]["label"] == "Fidelity …4567"


def test_same_file_twice_gives_one_account(acc):
    a, b = acc.resolve(stmt()), acc.resolve(stmt())
    assert a.account_key == b.account_key and a.created and not b.created
    assert len(acc.repo.list_accounts()) == 1


def test_label_forms():
    assert make_label("wealthfront", "TS01", None) == "Wealthfront …TS01"
    assert make_label("generic", None, "Joint") == "Generic Joint"


# --- Account rules table ---------------------------------------------------------------


def test_rule_unknown_type_until_answered_then_remembered(acc):
    r = acc.resolve(stmt(hint="401k"))
    assert acc.type_label(r.account_key) == "Unknown type"
    (item,) = kinds(acc, "unknown_account_type")
    assert item == {"account": r.account_key, "suggested": "401k"}  # a suggestion, not applied
    acc.set_type(r.account_key, "401k")
    assert acc.type_label(r.account_key) == "401k" and kinds(acc, "unknown_account_type") == []
    acc.resolve(stmt())  # seen again: not asked again
    assert kinds(acc, "unknown_account_type") == []
    with pytest.raises(ValueError):
        acc.set_type(r.account_key, "piggy bank")


def test_rule_no_account_number_waits_for_a_name(acc):
    s = stmt(acct=None)
    with pytest.raises(NeedsName):
        acc.resolve(s)
    assert kinds(acc, "unnamed_account") == [{"institution": "fidelity", "source": "fidelity"}]
    r = acc.resolve(s, user_name="Joint savings")
    assert r.label == "Fidelity Joint savings"
    assert acc.resolve(s, user_name="Joint savings").account_key == r.account_key


def test_rule_close_keeps_history(acc):
    r = acc.resolve(stmt())
    acc.close(r.account_key, date(2026, 12, 1))
    row = acc.repo.get_account(r.account_key)
    assert (row["status"], row["closed_on"]) == ("closed", "2026-12-01")
    with pytest.raises(LookupError):
        acc.close("nope")


def test_rule_stale_warning_at_threshold(acc):
    r = acc.resolve(stmt())
    acc.repo.conn.execute(
        "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, status, "
        "imported_at) VALUES (?, '2026-10-01', 'file', 'fidelity', 'active', 't')",
        (r.account_key,),
    )
    assert acc.warnings(today=date(2026, 11, 15)) == []  # exactly 45 days: not yet stale
    (w,) = acc.warnings(today=date(2026, 11, 16))
    assert w.startswith("stale: Fidelity …4567")


def test_rule_mixed_dates_warning_at_threshold(acc):
    for n, d in (("A1111", "2026-11-01"), ("B2222", "2026-11-15"), ("C3333", "2026-11-16")):
        r = acc.resolve(stmt(acct=n))
        acc.repo.conn.execute(
            "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, status, "
            "imported_at) VALUES (?, ?, 'file', 'fidelity', 'active', 't')",
            (r.account_key, d),
        )
    w = acc.warnings(today=date(2026, 11, 20))
    assert len(w) == 1 and "mixed dates" in w[0] and "15 days" in w[0]
    acc.config = Config(mixed_dates_days=15)
    assert acc.warnings(today=date(2026, 11, 20)) == []


def test_rule_same_number_at_two_institutions_is_flagged_and_resolvable(acc):
    a = acc.resolve(stmt(inst="fidelity", acct="Z1234567"))
    b = acc.resolve(stmt(inst="wealthscape", acct="Z1234567"))
    assert a.account_key != b.account_key
    (item,) = kinds(acc, "duplicate_account")
    assert sorted(item["accounts"]) == sorted([a.account_key, b.account_key])
    acc.mark_authoritative(keep=a.account_key, ignore=b.account_key)
    row = acc.repo.get_account(b.account_key)
    assert (row["status"], row["duplicate_of"]) == ("ignored_duplicate", a.account_key)
    assert kinds(acc, "duplicate_account") == []
    assert acc.resolve(stmt(inst="wealthscape", acct="Z1234567")).ignored


def _put(acc, key, items):
    sid = acc.repo.conn.execute(
        "INSERT INTO snapshots (account_key, statement_date, date_source, source_id, status, "
        "imported_at) VALUES (?, '2026-11-01', 'file', 'x', 'active', 't')",
        (key,),
    ).lastrowid
    for sym, cents in items:
        acc.repo.conn.execute(
            "INSERT INTO positions (snapshot_id, symbol, description, market_value_cents, raw_row) "
            "VALUES (?, ?, 'd', ?, '{}')",
            (sid, sym, cents),
        )


def test_rule_identical_positions_across_institutions(acc):
    a = acc.resolve(stmt(inst="fidelity", acct="AAAA1111")).account_key
    b = acc.resolve(stmt(inst="wealthscape", acct="BBBB2222")).account_key
    c = acc.resolve(stmt(inst="wealthfront", acct="CCCC3333")).account_key
    _put(acc, a, [("VTI", 100), ("VXUS", 50)])
    _put(acc, b, [("VXUS", 50), ("VTI", 100)])
    _put(acc, c, [("VTI", 100)])
    assert acc.find_identical_positions() == [(a, b)]
    assert len(kinds(acc, "duplicate_account")) == 1


def test_second_source_for_one_account_is_rejected_until_switched(acc):
    r = acc.resolve(stmt(inst="fidelity", source="fidelity"))
    with pytest.raises(SourceConflict):
        acc.resolve(stmt(inst="fidelity", source="generic"))
    acc.set_source(r.account_key, "generic")
    assert acc.resolve(stmt(inst="fidelity", source="generic")).account_key == r.account_key


def test_find_by_label_or_prefix(acc):
    r = acc.resolve(stmt())
    assert acc.find("…4567") == r.account_key and acc.find(r.account_key[:8]) == r.account_key
    with pytest.raises(LookupError):
        acc.find("zzz")


def test_rename_sets_the_friendly_name_and_never_the_label(acc):
    r = acc.resolve(stmt())
    label = acc.repo.get_account(r.account_key)["label"]
    acc.rename(r.account_key, "Dad's 401k")
    row = acc.repo.get_account(r.account_key)
    assert (row["label"], row["friendly_name"], row["shown_name"]) == (
        label,
        "Dad's 401k",
        "Dad's 401k",
    )
    acc.rename(r.account_key, " ")  # was: an error. An empty name clears the friendly name
    row = acc.repo.get_account(r.account_key)
    assert (row["label"], row["friendly_name"], row["shown_name"]) == (label, None, label)


def test_find_matches_the_label_or_the_friendly_name(acc):
    r = acc.resolve(stmt())
    acc.rename(r.account_key, "Dad's 401k")
    assert acc.find("…4567") == r.account_key  # the label
    assert acc.find("Dad's 401k") == r.account_key  # the friendly name, exactly
    assert acc.find("dad") == r.account_key  # a fragment of it
    o = acc.resolve(stmt(acct="Z7654321"))
    acc.rename(o.account_key, "Dad's IRA")
    with pytest.raises(LookupError):
        acc.find("dad")  # two matches


def test_a_second_statement_for_a_renamed_account_keeps_the_name(acc):
    r = acc.resolve(stmt())
    acc.rename(r.account_key, "Dad's 401k")
    again = acc.resolve(stmt(d=date(2026, 12, 29)))
    assert again.account_key == r.account_key and not again.created
    assert acc.repo.get_account(r.account_key)["friendly_name"] == "Dad's 401k"
