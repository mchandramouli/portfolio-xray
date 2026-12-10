"""Small fixes from the 3a review (task 3.7d)."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.progress import DbSink
from portfolio_xray.secrets import OPENFIGI_KEY, SecretStore
from portfolio_xray.sync import run_sync
from test_secrets import FakeKeychain

B = Path(__file__).parent / "fixtures/brokers"
SAMPLES = [
    B / "fidelity/Portfolio_Positions_Nov-29-2026.csv",
    B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv",
    B / "wealthfront/open-tax-lots-2026-11-29.csv",
    B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls",
]
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


class DeletableKeychain(FakeKeychain):
    def delete_password(self, service, user):
        self.items.pop((service, user), None)


def test_clear_removes_the_key_from_the_keychain_and_the_file(tmp_path):
    kc = DeletableKeychain()
    store = SecretStore(tmp_path, keychain=kc)
    store.set(OPENFIGI_KEY, "abcd-1234-efgh")  # lands in the keychain
    (tmp_path / "secrets").mkdir(exist_ok=True)
    (tmp_path / "secrets" / OPENFIGI_KEY).write_text("abcd-1234-efgh")  # and a stray file copy
    store.delete(OPENFIGI_KEY)
    assert store.get(OPENFIGI_KEY) is None
    assert kc.get_password("portfolio-xray", OPENFIGI_KEY) is None
    assert not (tmp_path / "secrets" / OPENFIGI_KEY).exists()


def test_clear_on_the_file_path_and_with_a_failing_keychain(tmp_path):
    store = SecretStore(tmp_path, keychain=None)
    store.set(OPENFIGI_KEY, "abcd-1234-efgh")
    store.delete(OPENFIGI_KEY)
    assert store.get(OPENFIGI_KEY) is None
    broken = SecretStore(tmp_path, keychain=FakeKeychain(broken=True))
    broken._write_file(OPENFIGI_KEY, "abcd-1234-efgh")
    broken.delete(OPENFIGI_KEY)  # the keychain raises; the file still goes
    assert broken.get(OPENFIGI_KEY) is None


def test_a_first_sync_of_the_four_samples_refreshes_nothing_and_says_so(tmp_path):
    ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get)
    for f in SAMPLES:
        shutil.copy(f, ctx.paths.inbox)
    rep = run_sync(ctx, sink=DbSink(ctx.paths.db))
    assert rep["refreshed"] == {"funds": 0, "securities": 0, "filings": 0}
    c = sqlite3.connect(ctx.paths.db)
    lines = [r[0] for r in c.execute("SELECT text FROM sync_activity")]
    assert not any("Refreshing" in t or "Checking for new holdings" in t for t in lines)
    placeholders = c.execute("SELECT COUNT(*) FROM securities WHERE fetched_at IS NULL").fetchone()[
        0
    ]
    assert placeholders > 0  # the rows that used to count as stale exist, and are skipped


def test_no_activity_line_calls_a_stock_a_fund(tmp_path):
    ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), RECORDED.get)
    for f in SAMPLES[1:3]:
        shutil.copy(f, ctx.paths.inbox)
    run_sync(ctx, sink=DbSink(ctx.paths.db))
    c = sqlite3.connect(ctx.paths.db)
    funds = {r[0] for r in c.execute("SELECT fund_ticker FROM fund_profiles")}
    said = [r[0] for r in c.execute("SELECT text FROM sync_activity")]
    named = {
        t.removeprefix("Looking up fund ").removesuffix("...")
        for t in said
        if t.startswith("Looking up fund ")
    }
    assert named and named <= funds
    stocks = {
        r[0].removeprefix("TICKER:")
        for r in c.execute("SELECT security_id FROM securities WHERE security_type = 'EQUITY'")
    }
    assert not (named & stocks)


def test_the_step_comment_matches_the_code():
    sql = Path("src/portfolio_xray/db/migrations/0001_init.sql").read_text()
    assert "reading | classifying | looking up funds | NULL" in sql
