"""Full offline end to end (task 3.11): all four samples, the shipped bundle, replay mode.

Nothing here can reach a network: the HTTP client is replay-only with no recordings, the
provider answers from a recorded file, and the bundle supplies every lookup. A request the
bundle cannot answer is counted, not made.
"""

import json
import shutil
from pathlib import Path

import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.bundle import BUNDLE_ENV, DEFAULT_PATH
from portfolio_xray.classify.fund_level import lookup_category
from portfolio_xray.config import load_overrides
from portfolio_xray.http import HttpClient, NotRecorded, Recorder
from portfolio_xray.paths import INBOX_ENV
from portfolio_xray.sync import run_sync

ROOT = Path(__file__).parent.parent
B = Path(__file__).parent / "fixtures/brokers"
SAMPLES = {
    "fidelity": (B / "fidelity/Portfolio_Positions_Nov-29-2026.csv", 116434183),
    "wealthscape": (B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv", 945482805),
    "wealthfront": (B / "wealthfront/open-tax-lots-2026-11-29.csv", 13496502),
    "wellsfargo": (B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls", 22849313),
}
RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
FAKE_CONTACT = "Test Person person@example.invalid"  # turns look-through on; goes nowhere


class NoNetwork(HttpClient):
    """Replay-only. Counts each request it is asked for and refuses it."""

    def __init__(self, tmp):
        super().__init__(mode="replay", recorder=Recorder(tmp))
        self.asked: list[str] = []

    def _send(self, method, url, params, body):
        self.asked.append(url)
        raise NotRecorded(f"offline: {method} {url}")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.delenv(INBOX_ENV, raising=False)
    mp.setenv("PORTFOLIO_NO_KEYCHAIN", "1")
    mp.setenv(BUNDLE_ENV, str(DEFAULT_PATH))
    mp.setenv("SEC_USER_AGENT", FAKE_CONTACT)
    tmp = tmp_path_factory.mktemp("e2e_bundle")
    http = NoNetwork(tmp / "none")
    provider_calls: list[str] = []

    def fetch(t):
        provider_calls.append(t)
        return RECORDED.get(t)

    ctx = cli.make_context(tmp / "data", FixedSalt("e2e"), fetch, http=http)
    ctx.classifier.overrides = load_overrides(ROOT / "config/overrides.401k.example.yaml")
    for path, _ in SAMPLES.values():
        shutil.copy(path, ctx.paths.inbox)
    report = run_sync(ctx)
    yield ctx, report, http, provider_calls
    mp.undo()


def test_every_file_is_done_and_the_run_needed_no_network(world):
    ctx, report, http, provider_calls = world
    assert sorted(f["status"] for f in report["files"]) == ["done"] * 4
    assert provider_calls == []  # the bundle answered every security and fund
    for u in http.asked:  # whatever was asked for was refused; none of it is a bundled thing
        assert "browse-edgar" in u, u
    assert len(http.asked) <= 2


def test_totals_match_the_samples(world):
    ctx, *_ = world
    got = dict(
        ctx.repo.conn.execute(
            "SELECT s.source_id, SUM(e.value_cents) FROM exposures e "
            "JOIN snapshots s USING(snapshot_id) GROUP BY s.source_id"
        ).fetchall()
    )
    assert got == {k: v[1] for k, v in SAMPLES.items()}


def test_every_position_reconciles_and_nothing_is_dropped(world):
    ctx, *_ = world
    for (sid,) in ctx.repo.conn.execute("SELECT snapshot_id FROM snapshots"):
        assert ctx.repo.reconciliation_failures(sid) == []
    orphans = ctx.repo.conn.execute(
        "SELECT COUNT(*) FROM positions p WHERE market_value_cents IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM exposures e WHERE e.position_id = p.position_id)"
    ).fetchone()[0]
    assert orphans == 0
    assert (
        ctx.repo.conn.execute("SELECT COUNT(*) FROM snapshots WHERE status='building'").fetchone()[
            0
        ]
        == 0
    )


def fund_dollars(ctx):
    """(look-through exposure dollars, all dollars) among funds that can be looked through:
    positions the provider knows as a fund, leaving out Alternatives and cash funds (never looked
    through, by design). Stocks, cash, private equity and 401(k) plan funds (no symbol) are not
    in it. A fund whose filing is missing stays at fund level and counts against the share."""
    conn = ctx.repo.conn
    cats = {r[0]: r[1] for r in conn.execute("SELECT fund_ticker, category FROM fund_profiles")}
    total = look = 0
    for p in conn.execute(
        "SELECT p.position_id, p.symbol, p.market_value_cents v FROM positions p "
        "JOIN snapshots s USING(snapshot_id) WHERE p.market_value_cents IS NOT NULL"
    ):
        sym = (p["symbol"] or "").upper().replace(".", "-")
        cat = lookup_category(cats.get(sym))
        if sym not in cats or (cat is not None and cat.kind in ("alt", "cash")):
            continue
        total += p["v"]
        look += conn.execute(
            "SELECT COALESCE(SUM(value_cents), 0) FROM exposures "
            "WHERE position_id = ? AND method = 'lookthrough'",
            (p["position_id"],),
        ).fetchone()[0]
    return look, total


def test_at_least_90_percent_of_fund_dollars_that_can_be_looked_through_are_lookthrough(world):
    ctx, *_ = world
    look, total = fund_dollars(ctx)
    assert total > 0
    assert look / total >= 0.90, f"{look / total:.1%}"


def test_direct_stocks_are_reference_and_top_names_holds_no_fund(world):
    from portfolio_xray.ui import queries as q

    ctx, *_ = world
    df = q.load_exposures(ctx.repo.conn)
    direct = df[
        (df["source_holding"] == df["underlying_name"].str.upper())
        | df["method"].isin(["reference", "heuristic"])
    ]
    assert (df["method"] == "reference").any()
    names = q.top_names(df, 60)
    funds = {
        r[0] for r in ctx.repo.conn.execute("SELECT name FROM fund_profiles WHERE name IS NOT NULL")
    }
    assert not (set(names["name"]) & funds)
    assert len(direct) > 0


def test_a_second_run_changes_nothing_and_asks_for_nothing(world):
    ctx, _, http, _ = world
    before = len(http.asked)
    counts = lambda: [  # noqa: E731
        ctx.repo.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608
        for t in ("snapshots", "positions", "exposures", "review_items")
    ]
    a = counts()
    rep = run_sync(ctx)
    assert rep["files"] == [] and counts() == a and len(http.asked) == before
