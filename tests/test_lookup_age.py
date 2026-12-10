"""One age limit and a safe failure (task 3.25). Offline: stored fetch dates are aged in place
and every outbound request is refused or answered by a stub. The four samples run on the shipped
bundle, so the numbers are the bundle's."""

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.config import Config, load_config, load_overrides
from portfolio_xray.freshness import FetchError, Freshness, host_failure, line
from portfolio_xray.http import HttpClient, NotRecorded, Recorder, Response
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sync import run_sync

ROOT = Path(__file__).parent.parent
B = Path(__file__).parent / "fixtures/brokers"
SAMPLES = [
    B / "fidelity/Portfolio_Positions_Nov-29-2026.csv",
    B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv",
    B / "wealthfront/open-tax-lots-2026-11-29.csv",
    B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls",
]
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
CONTACT = "Test Person person@example.invalid"
TOTAL = 1098262803
LOOKTHROUGH_SHARE = 32.3  # of all dollars, the Phase 2 figure the exit check names


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    monkeypatch.setenv(BUNDLE_ENV, str(DEFAULT_PATH))
    monkeypatch.setenv("SEC_USER_AGENT", CONTACT)


class Refusing(HttpClient):
    """Replay-only: records the request and refuses it, like a machine with no network."""

    def __init__(self, tmp):
        super().__init__(mode="replay", recorder=Recorder(tmp))
        self.asked: list[str] = []

    def _send(self, method, url, params, body):
        self.asked.append(url)
        raise NotRecorded(f"offline: {method} {url}")


def stored_fund_list_answer() -> bytes:
    """What the SEC's fund list returns, built from the bundle's own copy of it."""
    import gzip
    import tempfile

    raw = Path(tempfile.mkdtemp()) / "b.db"
    with gzip.open(DEFAULT_PATH, "rb") as f, open(raw, "wb") as o:
        shutil.copyfileobj(f, o)
    rows = sqlite3.connect(raw).execute("SELECT cik, series_id, class_id, fund_ticker FROM funds")
    return json.dumps(
        {"fields": ["cik", "seriesId", "classId", "symbol"], "data": [list(r) for r in rows]}
    ).encode()


class Counting:
    """The data provider: answers from the recording and counts what it was asked."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, t):
        self.calls.append(t)
        if self.fail:
            from portfolio_xray.providers.base import ProviderError

            raise ProviderError(f"{t}: offline")
        return RECORDED.get(t)


def age(db: Path, days: int) -> None:
    """Move every stored fetch date `days` into the past."""
    c = sqlite3.connect(db)
    then = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    for t in ("securities", "fund_profiles", "fund_filings", "funds", "identifier_map"):
        c.execute(f"UPDATE {t} SET fetched_at = ? WHERE fetched_at IS NOT NULL", (then,))  # noqa: S608
    c.commit()
    c.close()


def run_samples(tmp, *, http, fetch, age_days=0, lookup_max_age=None, extra_config=""):
    """Seed a database from the bundle, age it, run the four samples. Returns (ctx, report)."""
    data = tmp / "data"
    ctx0 = cli.make_context(data, FixedSalt("a"), lambda t: None, http=http)  # seeds the bundle
    ctx0.repo.close()
    if age_days:
        age(data / "portfolio.db", age_days)
    if lookup_max_age:
        (data / "config").mkdir(parents=True, exist_ok=True)
        (data / "config" / "config.yaml").write_text(
            f"lookup_max_age_days: {lookup_max_age}\n{extra_config}"
        )
    ctx = cli.make_context(data, FixedSalt("a"), fetch, http=http)
    ctx.classifier.overrides = load_overrides(ROOT / "config/overrides.401k.example.yaml")
    for f in SAMPLES:
        shutil.copy(f, ctx.paths.inbox)
    return ctx, run_sync(ctx)


def shares(ctx) -> dict:
    q = ctx.repo.conn.execute
    total = q("SELECT SUM(value_cents) FROM exposures").fetchone()[0]
    by = {m: v for m, v in q("SELECT method, SUM(value_cents) FROM exposures GROUP BY method")}
    return {
        "total": total,
        "unclassified": round(100.0 * by.get("unclassified", 0) / total, 2),
        "lookthrough": round(100.0 * by.get("lookthrough", 0) / total, 1),
    }


@pytest.fixture(scope="module")
def fresh_run(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    mp.setenv(BUNDLE_ENV, str(DEFAULT_PATH))
    mp.setenv("SEC_USER_AGENT", CONTACT)
    tmp = tmp_path_factory.mktemp("fresh")
    ctx, rep = run_samples(tmp, http=Refusing(tmp / "n"), fetch=Counting())
    out = (shares(ctx), rep)
    ctx.repo.close()
    mp.undo()
    return out


# --- the config -------------------------------------------------------------------------------
def test_the_default_is_90_days_and_it_is_one_setting(tmp_path):
    assert Config().lookup_max_age_days == 90
    f = tmp_path / "c.yaml"
    f.write_text("lookup_max_age_days: 45\n")
    assert load_config(f).lookup_max_age_days == 45
    for bad in ("0", "-5", "ninety", "1.5", "true"):
        f.write_text(f"lookup_max_age_days: {bad}\n")
        with pytest.raises(Exception, match="lookup_max_age_days"):
            load_config(f)


def test_there_is_no_other_age_in_the_code():
    import re

    src = "".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    assert not re.search(r"max_age_days:\s*int\s*=\s*30", src)
    assert "days=30" not in src and "timedelta(days=30)" not in src


def test_every_store_uses_the_configured_age(tmp_path):
    ctx = cli.make_context(tmp_path / "d", FixedSalt("a"), lambda t: None, http=Refusing(tmp_path))
    try:
        f = ctx.classifier.provider.freshness
        assert f.max_age == timedelta(days=90)
        assert ctx.classifier.lookthrough.nport.freshness is f
        assert ctx.classifier.lookthrough.tickers.freshness is f
    finally:
        ctx.repo.close()
    (tmp_path / "e" / "config").mkdir(parents=True)
    (tmp_path / "e" / "config" / "config.yaml").write_text("lookup_max_age_days: 20\n")
    ctx = cli.make_context(tmp_path / "e", FixedSalt("a"), lambda t: None, http=Refusing(tmp_path))
    try:
        assert ctx.classifier.provider.freshness.max_age == timedelta(days=20)
        assert ctx.classifier.lookthrough.nport.max_age == timedelta(days=20)
    finally:
        ctx.repo.close()


# --- the exit check ------------------------------------------------------------------------------
def test_aged_120_days_with_no_network_gives_the_same_numbers_as_a_fresh_run(tmp_path, fresh_run):
    fresh_shares, _ = fresh_run
    assert fresh_shares["total"] == TOTAL and fresh_shares["lookthrough"] == LOOKTHROUGH_SHARE
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    t0 = datetime.now()
    ctx, rep = run_samples(tmp_path, http=http, fetch=calls, age_days=120)
    took = (datetime.now() - t0).total_seconds()
    try:
        assert [f["status"] for f in rep["files"]] == ["done"] * 4
        assert shares(ctx) == fresh_shares  # same total, same Unclassified, same look-through
        assert took < 30, took  # seconds: nothing was retried per position
        assert ctx.repo.reconciliation_failures(1) == []
        rf = rep["refresh_failures"]
        assert rf["failed"] > 0 and "sec.gov" in rf["hosts"] and rf["oldest_used"]
        assert rf["oldest_used"] <= (datetime.now(UTC) - timedelta(days=119)).date().isoformat()
        assert rf["line"].startswith("Could not refresh")
        import re

        assert "$" not in rf["line"] and not re.search(r"\d\.\d", rf["line"])  # no amount
    finally:
        ctx.repo.close()


def test_one_failed_host_is_asked_once_per_run(tmp_path):
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    ctx, rep = run_samples(tmp_path, http=http, fetch=calls, age_days=120)
    try:
        sec = [u for u in http.asked if "sec.gov" in u]
        assert len(sec) == 1, sec  # the first request failed; no other fund asked again
        assert len(calls.calls) <= 2, calls.calls  # and the provider: once, then not again
        assert not [u for u in http.asked if "openfigi" in u]  # stored identifiers, not stale-asked
    finally:
        ctx.repo.close()


def test_aged_120_days_with_the_network_answering_refreshes_and_stamps(tmp_path):
    from portfolio_xray.sec.nport import FEED_URL
    from portfolio_xray.sec.tickers import TICKERS_URL

    class Answering(Refusing):
        """Answers the filing feed with no filings (a quiet fund), and everything else refused."""

        def _send(self, method, url, params, body):
            self.asked.append(url)
            if url == TICKERS_URL:
                return Response(200, LIST)
            if url == FEED_URL:
                return Response(200, b"<feed></feed>")
            raise NotRecorded("offline")

    LIST = stored_fund_list_answer()
    http = Answering(tmp_path / "n")
    ctx, rep = run_samples(tmp_path, http=http, fetch=Counting(), age_days=120)
    try:
        assert rep["refreshed"]["filings"] > 0
        assert rep["refresh_failures"]["line"] is None
        newest = ctx.repo.conn.execute("SELECT MAX(fetched_at) FROM fund_filings").fetchone()[0]
        assert newest >= (datetime.now(UTC) - timedelta(minutes=5)).isoformat(timespec="seconds")
        # the data provider answered while the positions were classified (that is where a stale
        # entry is met first), so by the refresh step those were already stamped
        recent = (datetime.now(UTC) - timedelta(minutes=5)).isoformat(timespec="seconds")
        q = ctx.repo.conn.execute
        assert (
            q("SELECT COUNT(*) FROM securities WHERE fetched_at >= ?", (recent,)).fetchone()[0]
            > 100
        )
        assert (
            q("SELECT COUNT(*) FROM fund_profiles WHERE fetched_at < ?", (recent,)).fetchone()[0]
            == 0
        )
        stamped = q("SELECT COUNT(*) FROM fund_filings WHERE fetched_at >= ?", (recent,))
        assert stamped.fetchone()[0] == rep["refreshed"]["filings"]  # the funds held, no more
        # funds nobody holds are not asked for, so their stored filings stay as they were
        assert (
            q("SELECT COUNT(*) FROM fund_filings WHERE fetched_at < ?", (recent,)).fetchone()[0] > 0
        )
    finally:
        ctx.repo.close()


def test_aged_60_days_nothing_is_refetched(tmp_path):
    http, calls = Refusing(tmp_path / "n"), Counting()
    ctx, rep = run_samples(tmp_path, http=http, fetch=calls, age_days=60)
    try:
        # the one request is for a money-market fund the bundle holds no filing for: the same
        # request a fresh run makes. Nothing stored was asked for again.
        assert len(http.asked) == 1 and "browse-edgar" in http.asked[0] and calls.calls == []
        assert rep["refreshed"] == {"funds": 0, "securities": 0, "filings": 0}
        assert rep["refresh_failures"]["failed"] == 0 and rep["refresh_failures"]["line"] is None
    finally:
        ctx.repo.close()


def test_a_shorter_configured_age_is_used(tmp_path):
    """The same 60-day-old data is stale when the setting is 30."""
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    ctx, rep = run_samples(tmp_path, http=http, fetch=calls, age_days=60, lookup_max_age=30)
    try:
        assert rep["refresh_failures"]["failed"] > 0 and http.asked
    finally:
        ctx.repo.close()


def test_a_failed_refresh_is_not_stamped_so_the_next_run_asks_again(tmp_path):
    http, calls = Refusing(tmp_path / "n"), Counting(fail=True)
    ctx, rep = run_samples(tmp_path, http=http, fetch=calls, age_days=120)
    try:
        before = ctx.repo.conn.execute("SELECT MAX(fetched_at) FROM fund_filings").fetchone()[0]
        assert before <= (datetime.now(UTC) - timedelta(days=119)).isoformat()
        asked_first = len(http.asked)
        assert asked_first >= 1
        # a second run: a new context (a new run), the same stored data, still no network
        ctx2 = cli.make_context(tmp_path / "data", FixedSalt("a"), Counting(fail=True), http=http)
        shutil.copy(SAMPLES[2], ctx2.paths.inbox / "again.csv")
        rep2 = run_sync(ctx2)
        assert len(http.asked) > asked_first  # tried again, once more
        assert rep2["refresh_failures"]["failed"] > 0
        ctx2.repo.close()
    finally:
        ctx.repo.close()


# --- only a lookup with nothing stored can fail ---
def test_nothing_stored_and_no_network_is_unclassified_never_an_error(tmp_path):
    data = tmp_path / "data"
    ctx = cli.make_context(data, FixedSalt("a"), Counting(fail=True), http=Refusing(tmp_path / "n"))
    try:
        (ctx.paths.inbox / "x.csv").write_text(
            "institution,account,account_name,account_type,symbol,description,security_type,"
            "market_value,as_of\nAcme,A-1,Main,taxable,ZZZNEW,New Fund,MUTUAL_FUND,1000.00,"
            "2026-11-20\nAcme,A-1,Main,taxable,QQQQQ,Another,STOCK,500.00,2026-11-20\n"
        )
        rep = run_sync(ctx)
        assert [f["status"] for f in rep["files"]] == ["done"]
        rows = ctx.repo.conn.execute(
            "SELECT source_holding, method FROM exposures ORDER BY source_holding"
        ).fetchall()
        assert {m for _, m in rows} <= {"unclassified", "fund_level", "heuristic", "reference"}
        assert (
            sum(r[0] for r in ctx.repo.conn.execute("SELECT value_cents FROM exposures")) == 150000
        )
        # nothing was stored for them, so this is not a "failed refresh" of stored data
        assert rep["refresh_failures"]["failed"] == 0 and rep["refresh_failures"]["line"] is None
    finally:
        ctx.repo.close()


def test_a_stored_filing_is_kept_when_the_feed_returns_an_error_status(tmp_path):
    from portfolio_xray.sec.nport import FEED_URL

    class Erroring(Refusing):
        def _send(self, method, url, params, body):
            self.asked.append(url)
            return (
                Response(503, b"busy")
                if url == FEED_URL
                else Response(404, b"")
                if "sec.gov" in url
                else (_ for _ in ()).throw(NotRecorded("offline"))
            )

    http = Erroring(tmp_path / "n")
    ctx, rep = run_samples(tmp_path, http=http, fetch=Counting(), age_days=120)
    try:
        assert [f["status"] for f in rep["files"]] == ["done"] * 4
        assert rep["refresh_failures"]["failed"] > 0
        assert sum(1 for u in http.asked if "browse-edgar" in u) == 1  # a 503 takes the host out
    finally:
        ctx.repo.close()


def test_a_bad_answer_for_one_fund_does_not_take_the_host_out(tmp_path):
    from portfolio_xray.sec.nport import FEED_URL
    from portfolio_xray.sec.tickers import TICKERS_URL

    class Garbled(Refusing):
        def _send(self, method, url, params, body):
            self.asked.append(url)
            if url == TICKERS_URL:
                return Response(200, LIST)
            if url == FEED_URL:
                return Response(404, b"no such series")  # about this fund only
            raise NotRecorded("offline")

    LIST = stored_fund_list_answer()
    http = Garbled(tmp_path / "n")
    ctx, rep = run_samples(tmp_path, http=http, fetch=Counting(), age_days=120)
    try:
        assert sum(1 for u in http.asked if "browse-edgar" in u) > 1  # other funds still asked
        assert [f["status"] for f in rep["files"]] == ["done"] * 4
    finally:
        ctx.repo.close()


# --- the pieces ---
def test_which_failures_take_a_host_out():
    assert host_failure(FetchError("x", 503)) and host_failure(FetchError("x", 429))
    assert host_failure(FetchError("x")) and host_failure(TimeoutError())
    assert host_failure(NotRecorded("offline")) and host_failure(ConnectionError())
    assert not host_failure(FetchError("x", 404)) and not host_failure(ValueError("bad xml"))


def test_a_row_with_no_fetch_date_is_a_placeholder_not_stale():
    f = Freshness(90)
    assert f.is_fresh(None) and f.is_fresh("")
    assert not f.is_fresh((datetime.now(UTC) - timedelta(days=91)).isoformat())
    assert f.is_fresh((datetime.now(UTC) - timedelta(days=89)).isoformat())


def test_the_line_is_one_plain_sentence_with_no_amount():
    assert line(0, None) is None
    one = line(1, "2026-08-01")
    many = line(40, "2026-08-01")
    assert one.startswith("Could not refresh 1 stored lookup,") and "40 stored lookups" in many
    for s in (one, many):
        assert "$" not in s and s.count(".") == 3 and "2026-08-01" in s


def test_the_fund_list_failure_keeps_the_stored_list_and_is_asked_once(tmp_path):
    from portfolio_xray.db.connection import connect
    from portfolio_xray.db.migrate import migrate
    from portfolio_xray.db.repo import Repo
    from portfolio_xray.sec.tickers import TickerMap

    conn = connect(":memory:")
    migrate(conn)
    repo = Repo(conn)
    old = (datetime.now(UTC) - timedelta(days=200)).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO funds VALUES ('VOO','0000036405','S000002839','C000007800',?)", (old,)
    )
    http = Refusing(tmp_path)
    tm = TickerMap(repo, http, freshness=Freshness(90))
    assert tm.lookup("VOO").series_id == "S000002839"  # the stored list answers
    assert tm.lookup("VOO").series_id == "S000002839" and tm.lookup("VTI") is None
    assert len(http.asked) == 1  # asked once, whatever followed
    assert tm.freshness.report()["failed"] == 1 and tm.freshness.report()["oldest_used"] == old[:10]
    assert repo.funds_fetched_at() == old  # not stamped


def test_the_page_and_the_warnings_endpoint_carry_the_line(tmp_path):
    from engine_helpers import engine_client, wait_done

    c = engine_client(tmp_path)
    try:
        eng = c.app.state.engine
        assert c.get("/warnings").json() == []
        with eng.db.write() as repo:
            rid = repo.start_sync_run()
            repo.finish_sync_run(
                rid, "done", json.dumps({"refresh_failures": {"line": line(3, "2026-07-01")}})
            )
        w = c.get("/warnings").json()
        assert len(w) == 1 and w[0].startswith("Could not refresh 3 stored lookups")
        assert "$" not in w[0]
    finally:
        c.__exit__(None, None, None)
    _ = wait_done
