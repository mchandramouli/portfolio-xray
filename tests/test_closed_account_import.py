"""3.37 (e): a statement for a closed account is ignored. Offline, in-process engine."""

import pytest

from engine_helpers import WFR, WSC, drop, engine_client, wait_done
from portfolio_xray.paths import INBOX_ENV


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


@pytest.fixture
def eng(tmp_path):
    c = engine_client(tmp_path)
    yield c
    c.app.state.engine.job.join(30)
    c.__exit__(None, None, None)


def run(c, *files, as_name=None):
    drop(c.paths, *files, as_name=as_name)
    assert c.post("/sync").status_code == 200
    return wait_done(c)


def db(c):
    return c.app.state.engine.db.reader()


def total(c):
    return (
        db(c).execute("SELECT COALESCE(SUM(value_cents),0) FROM v_current_exposures").fetchone()[0]
    )


def snapshot_ids(c, key):
    """The ids of the account's snapshots: a re-import that replaces one changes its id."""
    rows = db(c).execute("SELECT snapshot_id FROM snapshots WHERE account_key = ?", (key,))
    return sorted(r[0] for r in rows)


def later_copy(tmp_path, src, name):
    """The same statement with one more blank line: different bytes, so a different file hash."""
    out = tmp_path / name
    out.write_bytes(src.read_bytes() + b"\n")
    return out


def test_a_later_statement_for_a_closed_account_is_ignored(eng, tmp_path):
    run(eng, WFR)
    key = db(eng).execute("SELECT account_key FROM accounts").fetchone()[0]
    assert eng.post(f"/accounts/{key}/close", json={}).status_code == 200
    before_total, before_snaps = total(eng), snapshot_ids(eng, key)
    assert before_total == 0  # the account left the totals

    later = later_copy(tmp_path, WFR, "open-tax-lots-2026-12-29.csv")
    summary = run(eng, later)

    assert snapshot_ids(eng, key) == before_snaps  # no new snapshot, none replaced
    assert total(eng) == before_total
    assert not (eng.paths.inbox / later.name).exists()
    assert (eng.paths.processed / later.name).exists() or list(
        eng.paths.processed.rglob(later.name)
    )
    label = db(eng).execute("SELECT label FROM accounts WHERE account_key=?", (key,)).fetchone()[0]
    text = f"{label} is closed, so this statement was not imported."
    f = next(x for x in summary["summary"]["files"] if x["name"] == later.name)
    assert f["status"] == "done"
    assert text in f["detail"]
    row = db(eng).execute("SELECT status FROM import_files WHERE filename=?", (later.name,))
    assert row.fetchone()[0] == "processed"


def test_a_file_with_one_closed_and_one_open_account_imports_the_open_one(eng, tmp_path):
    run(eng, WSC)
    keys = [r[0] for r in db(eng).execute("SELECT account_key FROM accounts ORDER BY label")]
    assert len(keys) > 1
    closed, others = keys[0], keys[1:]
    assert eng.post(f"/accounts/{closed}/close", json={}).status_code == 200
    closed_ids = snapshot_ids(eng, closed)
    open_ids = {k: snapshot_ids(eng, k) for k in others}
    open_total = total(eng)

    later = later_copy(tmp_path, WSC, "Portfolio_Positions_Dec-29-2026_910PMET.csv")
    summary = run(eng, later)

    assert snapshot_ids(eng, closed) == closed_ids  # the closed account is ignored
    for k in others:  # every open account was read again: its snapshot was replaced
        assert snapshot_ids(eng, k) != open_ids[k]
    assert total(eng) == open_total
    label = db(eng).execute("SELECT label FROM accounts WHERE account_key=?", (closed,))
    text = f"{label.fetchone()[0]} is closed, so this statement was not imported."
    f = next(x for x in summary["summary"]["files"] if x["name"] == later.name)
    assert f["status"] == "done"
    assert text in f["detail"]
    assert {a["account"] for a in summary["summary"]["accounts"]}.isdisjoint(
        {text.split(" is ")[0]}
    )
    row = db(eng).execute("SELECT status FROM import_files WHERE filename=?", (later.name,))
    assert row.fetchone()[0] == "processed"
