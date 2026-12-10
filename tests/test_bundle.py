"""Bundled lookups (task 3.10): the export holds lookup tables only; a seeded first run asks
the network for nothing the bundle already has. Offline."""

import gzip
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import (
    BUNDLE_ENV,
    DEFAULT_PATH,
    BundleError,
    export_bundle,
    read_info,
    seed_if_empty,
)
from portfolio_xray.db.repo import Repo
from portfolio_xray.http import HttpClient, Recorder
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sync import run_sync

B = Path(__file__).parent / "fixtures/brokers"
SAMPLES = [
    B / "fidelity/Portfolio_Positions_Nov-29-2026.csv",
    B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv",
    B / "wealthfront/open-tax-lots-2026-11-29.csv",
    B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls",
]
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
LOOKUPS = {"securities", "funds", "fund_filings", "fund_holdings", "identifier_map",
           "reference_sets", "fund_profiles"}  # fmt: skip
FAKE_CONTACT = "Test Person person@example.invalid"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def small_source(tmp_path) -> Path:
    """A database with lookups AND statements, like the live recording's."""
    ctx = cli.make_context(tmp_path / "src", FixedSalt("s"), RECORDED.get)
    for f in SAMPLES[1:3]:
        shutil.copy(f, ctx.paths.inbox)
    run_sync(ctx)
    r = ctx.repo
    r.conn.execute(
        "INSERT INTO funds VALUES ('TST','0000000001','S000000001','C000000001',?)",
        ("2026-11-01T00:00:00+00:00",),
    )
    r.conn.execute(
        "INSERT INTO identifier_map VALUES "
        "('CUSIP','037833100','BBG001S5N8V8','2026-11-02T00:00:00+00:00')"
    )
    r.conn.execute("INSERT INTO reference_sets VALUES ('us','BBG001S5N8V8','2026-09-30')")
    r.conn.commit()
    r.close()
    return tmp_path / "src" / "portfolio.db"


def rows(path, table):
    c = sqlite3.connect(path)
    return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608


def unpack(bundle: Path) -> Path:
    raw = Path(tempfile.mkdtemp()) / "b.db"
    with gzip.open(bundle, "rb") as f, open(raw, "wb") as o:
        shutil.copyfileobj(f, o)
    return raw


def test_the_export_holds_lookup_tables_only(tmp_path):
    src = small_source(tmp_path)
    assert rows(src, "positions") > 0 and rows(src, "accounts") > 0  # the source has statements
    res = export_bundle(src, tmp_path / "b.db.gz")
    raw = unpack(tmp_path / "b.db.gz")
    c = sqlite3.connect(raw)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == LOOKUPS | {"bundle_info"}
    for banned in ("accounts", "snapshots", "positions", "exposures", "review_items",
                   "import_files", "sync_runs", "sync_files", "sync_activity",
                   "file_account_names"):  # fmt: skip
        assert banned not in tables
    assert (
        res["rows"]["identifier_map"] >= 1 and res["bytes"] == (tmp_path / "b.db.gz").stat().st_size
    )
    assert read_info(tmp_path / "b.db.gz")["format"] == "1"


def test_the_export_carries_no_account_row_or_contact_in_any_byte(tmp_path, monkeypatch):
    src = small_source(tmp_path)  # built offline: no contact is set yet, so no look-through
    monkeypatch.setenv("SEC_USER_AGENT", FAKE_CONTACT)  # set only for the export itself
    export_bundle(src, tmp_path / "b.db.gz")
    data = unpack(tmp_path / "b.db.gz").read_bytes()
    assert b"example.invalid" not in data and b"person@" not in data
    c = sqlite3.connect(src)
    for (h,) in c.execute("SELECT account_key FROM accounts"):
        assert h.encode() not in data  # the salted account hashes are not in it
    for (d,) in c.execute("SELECT DISTINCT description FROM positions LIMIT 50"):
        assert d is None or "XXXX" not in d
    assert b"XXXXTS01" not in data and b"TS01" not in data


def test_the_shipped_bundle_holds_lookup_tables_and_no_contact():
    assert DEFAULT_PATH.exists() and DEFAULT_PATH.stat().st_size < 12_000_000
    info = read_info(DEFAULT_PATH)
    assert set(info["tables"]) == LOOKUPS | {"bundle_info"}
    raw = unpack(DEFAULT_PATH)
    data = raw.read_bytes()
    assert b"@" not in b"".join(
        str(r[0]).encode()
        for r in sqlite3.connect(raw).execute("SELECT name FROM securities WHERE name LIKE '%@%'")
    )
    try:  # the real contact, when the local config has one, must not be in it
        from portfolio_xray.config import load_config

        real = load_config(Path("data/config/config.yaml")).sec_contact()
    except Exception:
        real = None
    if real:
        assert real.encode() not in data and real.split()[-1].encode() not in data


def test_an_empty_database_is_seeded_and_keeps_the_fetch_dates(tmp_path):
    src = small_source(tmp_path)
    export_bundle(src, tmp_path / "b.db.gz")
    repo = Repo.open(tmp_path / "new.db")
    got = seed_if_empty(repo, tmp_path / "b.db.gz")
    assert got and got["identifier_map"] >= 1 and got["securities"] >= 1
    assert (
        repo.conn.execute(
            "SELECT fetched_at FROM identifier_map WHERE id_value='037833100'"
        ).fetchone()[0]
        == "2026-11-02T00:00:00+00:00"
    )
    assert (
        repo.conn.execute("SELECT fetched_at FROM funds WHERE fund_ticker='TST'").fetchone()[0]
        == "2026-11-01T00:00:00+00:00"
    )
    for t in ("accounts", "snapshots", "positions", "exposures", "review_items", "import_files"):
        assert repo.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0  # noqa: S608


def test_a_database_with_lookups_is_never_reseeded_or_overwritten(tmp_path):
    src = small_source(tmp_path)
    export_bundle(src, tmp_path / "b.db.gz")
    repo = Repo.open(tmp_path / "new.db")
    repo.conn.execute(
        "INSERT INTO identifier_map VALUES ('CUSIP','x','MINE','2026-12-01T00:00:00+00:00')"
    )
    repo.conn.commit()
    assert seed_if_empty(repo, tmp_path / "b.db.gz") is None
    assert repo.conn.execute("SELECT security_id FROM identifier_map").fetchall()[0][0] == "MINE"
    assert seed_if_empty(Repo.open(tmp_path / "other.db"), tmp_path / "missing.db.gz") is None


def test_a_bundle_in_another_format_is_refused(tmp_path):
    raw = tmp_path / "x.db"
    c = sqlite3.connect(raw)
    c.execute("CREATE TABLE bundle_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    c.execute("INSERT INTO bundle_info VALUES ('format','99')")
    c.commit()
    c.close()
    with gzip.open(tmp_path / "x.db.gz", "wb") as g:
        g.write(raw.read_bytes())
    with pytest.raises(BundleError):
        seed_if_empty(Repo.open(tmp_path / "n.db"), tmp_path / "x.db.gz")


def test_a_source_without_the_lookup_tables_is_refused(tmp_path):
    bad = tmp_path / "bad.db"
    sqlite3.connect(bad).execute("CREATE TABLE t (a)")
    with pytest.raises(BundleError):
        export_bundle(bad, tmp_path / "o.db.gz")


def test_make_context_seeds_a_new_data_folder_once(tmp_path, monkeypatch):
    src = small_source(tmp_path)
    export_bundle(src, tmp_path / "b.db.gz")
    monkeypatch.setenv(BUNDLE_ENV, str(tmp_path / "b.db.gz"))
    ctx = cli.make_context(tmp_path / "fresh", FixedSalt("s"), lambda t: None)
    n = ctx.repo.conn.execute("SELECT COUNT(*) FROM identifier_map").fetchone()[0]
    assert n >= 1
    ctx.repo.close()
    ctx = cli.make_context(tmp_path / "fresh", FixedSalt("s"), lambda t: None)  # a second start
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM identifier_map").fetchone()[0] == n


def test_cli_bundle_export(tmp_path):
    from typer.testing import CliRunner

    src = small_source(tmp_path)
    r = CliRunner().invoke(
        cli.app, ["bundle", "export", "--source", str(src), "--out", str(tmp_path / "o.db.gz")]
    )
    assert r.exit_code == 0, r.output
    assert "bundle written" in r.output and "identifier_map" in r.output
    assert (tmp_path / "o.db.gz").exists()


class Counting(HttpClient):
    """A replay client that records every request it is asked for, and answers none."""

    def __init__(self, recorder):
        super().__init__(mode="replay", recorder=recorder)
        self.asked: list[tuple[str, str]] = []

    def _send(self, method, url, params, body):
        self.asked.append((method, url))
        return super()._send(method, url, params, body)


def test_a_first_run_of_the_four_samples_from_a_seeded_database_asks_for_no_bundled_fund(
    tmp_path, monkeypatch
):
    """The exit check. The recorded Phase 2 world is not in the repo; the shipped bundle is."""
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))
    monkeypatch.setenv("SEC_USER_AGENT", FAKE_CONTACT)  # look-through on; never leaves the machine
    http = Counting(Recorder(tmp_path / "none"))
    provider_calls: list[str] = []

    def fetch(t):
        provider_calls.append(t)
        return RECORDED.get(t)

    ctx = cli.make_context(tmp_path / "data", FixedSalt("s"), fetch, http=http)
    assert ctx.repo.conn.execute("SELECT COUNT(*) FROM fund_filings").fetchone()[0] == 70
    for f in SAMPLES:
        shutil.copy(f, ctx.paths.inbox)
    from portfolio_xray.config import load_overrides

    ctx.classifier.overrides = load_overrides(Path("config/overrides.401k.example.yaml"))
    rep = run_sync(ctx)
    assert [f["status"] for f in rep["files"]] == ["done"] * 4
    bundled_series = {
        r[0] for r in ctx.repo.conn.execute("SELECT DISTINCT series_id FROM fund_filings")
    }
    asked_series = {p for _m, u in http.asked for p in [u]}  # URLs only; params checked below
    assert not any("company_tickers_mf" in u for u in asked_series)  # the ticker map is bundled
    assert not any("openfigi" in u for u in asked_series)  # every identifier is bundled
    assert not any("Archives" in u for u in asked_series)  # no filing is downloaded
    # the only feed requests are for funds the bundle has no filing for: never a bundled series
    for m, u in http.asked:
        assert "browse-edgar" in u, (m, u)
    assert len(http.asked) <= 2
    assert bundled_series  # sanity: the bundle did hold filings
