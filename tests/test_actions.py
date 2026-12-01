"""What the web app may change (task 3.9): each action alone, offline."""

import shutil
from pathlib import Path

import pytest

from portfolio_xray import actions, cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.config import load_config
from portfolio_xray.importer import file_hash
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sync import run_sync
from portfolio_xray.ui import queries as q

B = Path(__file__).parent / "fixtures/brokers"
WFR = B / "wealthfront/open-tax-lots-2026-11-29.csv"
NONUM = B / "generic/no_account_number.csv"
CONTACT = "Test Person person@example.invalid"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture
def ctx(tmp_path):
    return cli.make_context(tmp_path / "data", FixedSalt("s"), lambda t: None)


def test_contact_is_saved_and_read_back_and_a_bad_one_is_refused_without_echo(ctx):
    assert not q.sec_contact_set(ctx.paths.root)
    with pytest.raises(actions.ActionError) as e:
        actions.save_sec_contact(ctx.paths, "ab")
    assert "ab" not in str(e.value).replace("a name and an email", "")
    actions.save_sec_contact(ctx.paths, CONTACT)
    assert q.sec_contact_set(ctx.paths.root)
    assert load_config(ctx.paths.config_file).sec_contact() == CONTACT


def test_key_is_saved_and_cleared_and_a_bad_one_is_not_echoed(ctx):
    from portfolio_xray.secrets import SecretStore

    with pytest.raises(actions.ActionError) as e:
        actions.save_openfigi_key(ctx.paths, "bad key!")
    assert "bad key" not in str(e.value)
    assert actions.save_openfigi_key(ctx.paths, "abcd-1234-efgh") == "file"
    assert SecretStore(ctx.paths.root).openfigi_key() == "abcd-1234-efgh"
    actions.clear_openfigi_key(ctx.paths)
    assert SecretStore(ctx.paths.root).openfigi_key() is None


def test_name_and_type_an_account_and_the_review_item_closes(ctx):
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx)
    (a,) = q.accounts_for_editing(ctx.repo.conn)
    assert a["account_type"] is None
    assert len(ctx.repo.list_review_items("open", "unknown_account_type")) == 1
    actions.set_account_type(ctx.paths, a["account_key"], "Roth")
    actions.name_account(ctx.paths, a["account_key"], "  My Roth  ")
    row = ctx.repo.get_account(a["account_key"])
    assert (row["account_type"], row["label"]) == ("Roth", "My Roth")
    assert ctx.repo.list_review_items("open", "unknown_account_type") == []
    with pytest.raises(actions.ActionError):
        actions.set_account_type(ctx.paths, a["account_key"], "Brokerage?")
    with pytest.raises(actions.ActionError):
        actions.name_account(ctx.paths, a["account_key"], "  ")


def test_confirm_and_discard_a_held_snapshot_and_dismiss_an_item(ctx):
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx)
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    (ctx.paths.inbox / "short.csv").write_text("\n".join(lines[: len(lines) // 4]))
    run_sync(ctx)
    (item,) = ctx.repo.list_review_items("open", "drop_guard")
    import json

    sid = json.loads(item["ref"])["snapshot"]
    actions.discard_held(ctx.paths, sid)
    assert ctx.repo.get_snapshot(sid) is None
    with pytest.raises(actions.ActionError):
        actions.confirm_held(ctx.paths, sid)  # already gone: a plain sentence, not a traceback
    other = ctx.repo.add_review_item("failed_file", {"file": "x", "reason": "y"})
    actions.dismiss_item(ctx.paths, other)
    assert ctx.repo.list_review_items("open", "failed_file") == []
    with pytest.raises(actions.ActionError):
        actions.dismiss_item(ctx.paths, 99999)


def test_confirm_makes_the_held_snapshot_current(ctx):
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx)
    lines = WFR.read_text().splitlines()
    lines[0] = lines[0].replace("11/27/2026", "12/04/2026")
    (ctx.paths.inbox / "short.csv").write_text("\n".join(lines[: len(lines) // 4]))
    run_sync(ctx)
    import json

    sid = json.loads(ctx.repo.list_review_items("open", "drop_guard")[0]["ref"])["snapshot"]
    actions.confirm_held(ctx.paths, sid)
    assert [
        r[1]
        for r in ctx.repo.conn.execute(
            "SELECT snapshot_id, statement_date FROM v_current_snapshots"
        )
    ] == ["2026-12-04"]


def test_naming_a_waiting_file_is_recorded_and_the_next_sync_imports_it(ctx):
    shutil.copy(NONUM, ctx.paths.inbox)
    run_sync(ctx)
    (w,) = q.files_needing_a_name(ctx.repo.conn)
    assert w["file_hash"] == file_hash(ctx.paths.inbox / NONUM.name) and w["given"] is None
    with pytest.raises(actions.ActionError):
        actions.name_waiting_file(ctx.paths, w["file_hash"], "   ")
    actions.name_waiting_file(ctx.paths, w["file_hash"], "Joint   savings")
    rep = run_sync(ctx)
    assert [f["status"] for f in rep["files"]] == ["done"]
    assert q.files_needing_a_name(ctx.repo.conn) == []
    assert "Joint savings" in ctx.repo.conn.execute("SELECT label FROM accounts").fetchone()[0]
    assert (ctx.paths.processed / NONUM.name).exists()


def test_the_plain_review_list_leaves_out_kinds_with_their_own_screen(ctx):
    shutil.copy(WFR, ctx.paths.inbox)
    run_sync(ctx)
    kinds = {r["kind"] for r in q.open_review_items(ctx.repo.conn)}
    assert not kinds & {"unclassified", "unknown_account_type", "unnamed_account"}
