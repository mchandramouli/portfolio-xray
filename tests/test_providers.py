import pytest

from portfolio_xray.db.repo import Repo
from portfolio_xray.providers.base import ProviderError
from portfolio_xray.providers.cache import CachedProvider
from portfolio_xray.providers.symbols import normalize_symbol, ticker_security_id
from portfolio_xray.providers.yfinance_provider import (
    YFinanceProvider,
    fund_from_raw,
    security_from_raw,
)


def _fund(cat, asset=None, sectors=None, top=None, qt="MUTUALFUND", info_cat=None, name=None):
    return {
        "info": {"quoteType": qt, "longName": name, "category": info_cat},
        "fund": {
            "overview_category": cat,
            "asset_classes": asset or {},
            "sector_weightings": sectors or {},
            "top_holdings": top or {},
        },
    }


STOCK = {
    "info": {
        "quoteType": "EQUITY",
        "longName": "Berkshire Hathaway Inc.",
        "sector": "Financial Services",
        "country": "United States",
        "marketCap": 900_000_000_000,
        "category": None,
    },
    "fund": None,
}
ETF = _fund(
    "Large Blend",
    asset={"stockPosition": 0.99, "cashPosition": 0.01, "bondPosition": 0.0},
    sectors={"technology": 0.4, "healthcare": 0.6},
    top={"AAPL": 0.07},
    qt="ETF",
    info_cat="Large Blend",
    name="Vanguard S&P 500",
)
MF_OVERVIEW_ONLY = _fund("Target-Date 2055", asset={"stockPosition": 0.9}, name="Target 2055")
MF_INFO_ONLY = _fund(None, info_cat="Large Growth")
MF_NO_CATEGORY = _fund(
    None, asset={"stockPosition": 1.0}, sectors={"energy": 1.0}, name="Active Fund"
)


class Fetcher:
    def __init__(self, table):
        self.table, self.calls = table, []

    def __call__(self, ticker):
        self.calls.append(ticker)
        if ticker == "BOOM":
            raise ProviderError("network down")
        return self.table.get(ticker)


@pytest.mark.parametrize("raw", ["BRKB", "BRK.B", "BRK/B", "BRK-B", " brkb ", "brk.b"])
def test_berkshire_forms_all_map_to_the_providers_symbol(raw):
    assert normalize_symbol(raw) == "BRK-B"
    assert ticker_security_id(raw) == "TICKER:BRK-B"


def test_normalize_other_cases():
    assert normalize_symbol("VTI") == "VTI" and normalize_symbol("SPAXX**") == "SPAXX"
    assert normalize_symbol("BF.B") == "BF-B" and normalize_symbol("") is None
    assert normalize_symbol(None) is None and normalize_symbol("**") is None
    assert normalize_symbol("XYZ", {"XYZ": "abc-d"}) == "ABC-D"  # user alias wins
    assert normalize_symbol("BRKB", {"BRKB": "BRK-A"}) == "BRK-A"


def test_security_mapping():
    s = security_from_raw("BRK-B", STOCK)
    assert (s.name, s.sector, s.country, s.market_cap, s.security_type) == (
        "Berkshire Hathaway Inc.", "Financial Services", "United States", 900_000_000_000, "EQUITY",
    )  # fmt: skip
    assert (
        security_from_raw("X", {"info": {"quoteType": "EQUITY", "marketCap": 0}}).market_cap is None
    )


def test_fund_category_precedence():
    assert fund_from_raw("VOO", ETF).category == "Large Blend"
    assert fund_from_raw("TD", MF_OVERVIEW_ONLY).category == "Target-Date 2055"
    assert fund_from_raw("LG", MF_INFO_ONLY).category == "Large Growth"
    assert fund_from_raw("FCNTX", MF_NO_CATEGORY).category is None  # none, not a guess
    both = {"info": {"category": "B"}, "fund": {"overview_category": "A"}}
    assert fund_from_raw("X", both).category == "A"  # overview first


def test_fund_fields_and_non_fund():
    f = fund_from_raw("VOO", ETF)
    assert f.asset_classes == {"stockPosition": 0.99, "cashPosition": 0.01}  # zeros dropped
    assert f.sector_weightings["technology"] == 0.4 and f.top_holdings == (("AAPL", 0.07),)
    assert fund_from_raw("BRK-B", STOCK) is None


def test_provider_maps_symbols_and_memoizes():
    fx = Fetcher({"BRK-B": STOCK, "VOO": ETF})
    p = YFinanceProvider(fx)
    assert p.security("BRKB").name == "Berkshire Hathaway Inc."
    assert p.security("BRK.B") and p.security("BRK/B")
    assert fx.calls == ["BRK-B"] and p.calls == 1
    assert p.security("NOPE") is None and p.fund("") is None
    assert p.fund("VOO").category == "Large Blend" and p.fund("BRKB") is None


def test_cache_hit_avoids_a_second_call():
    repo = Repo.open(":memory:")
    fx = Fetcher({"BRK-B": STOCK, "VOO": ETF})
    c1 = CachedProvider(YFinanceProvider(fx), repo)
    assert c1.security("BRKB").sector == "Financial Services"
    assert c1.fund("VOO").category == "Large Blend"
    n = len(fx.calls)
    c2 = CachedProvider(YFinanceProvider(fx), repo)  # a new run: fresh provider memo
    assert c2.security("BRK.B").sector == "Financial Services"
    assert c2.security("BRK/B").market_cap == 900_000_000_000
    assert c2.fund("VOO").top_holdings == (("AAPL", 0.07),)
    assert len(fx.calls) == n
    assert repo.get_security("TICKER:BRK-B")["provider"] == "yfinance"


def test_unknown_ticker_is_cached_as_a_miss():
    repo = Repo.open(":memory:")
    fx = Fetcher({})
    for _ in range(2):
        assert CachedProvider(YFinanceProvider(fx), repo).security("NOPE") is None
    assert fx.calls == ["NOPE"]


def test_transient_error_is_not_cached_and_old_data_is_kept():
    repo = Repo.open(":memory:")
    c = CachedProvider(YFinanceProvider(Fetcher({})), repo)
    assert c.security("BOOM") is None and c.errors == ["network down"]
    assert repo.get_security("TICKER:BOOM") is None  # retried next run
    assert c.fund("BOOM") is None and repo.get_fund_profile("BOOM") is None


def test_stale_entry_is_refetched_and_survives_a_failure():
    repo = Repo.open(":memory:")
    fx = Fetcher({"VOO": ETF})
    CachedProvider(YFinanceProvider(fx), repo).fund("VOO")
    repo.conn.execute("UPDATE fund_profiles SET fetched_at = '2020-01-01T00:00:00+00:00'")
    CachedProvider(YFinanceProvider(fx), repo).fund("VOO")
    assert fx.calls == ["VOO", "VOO"]
    repo.conn.execute("UPDATE fund_profiles SET fetched_at = '2020-01-01T00:00:00+00:00'")
    down = CachedProvider(YFinanceProvider(Fetcher({"VOO": None})), repo)
    assert down.fund("VOO") is None  # provider now says "not a fund"
    repo.put_fund_profile("BOOM", "x", "Large Blend", "{}", "{}", "[]")
    repo.conn.execute("UPDATE fund_profiles SET fetched_at = '2020-01-01T00:00:00+00:00'")
    assert (
        CachedProvider(YFinanceProvider(Fetcher({})), repo).fund("BOOM").category == "Large Blend"
    )


def test_fund_with_no_category_round_trips_through_the_cache():
    repo = Repo.open(":memory:")
    fx = Fetcher({"FCNTX": MF_NO_CATEGORY})
    assert CachedProvider(YFinanceProvider(fx), repo).fund("FCNTX").category is None
    f = CachedProvider(YFinanceProvider(fx), repo).fund("FCNTX")
    assert f.category is None and f.sector_weightings == {"energy": 1.0} and len(fx.calls) == 1


# --- recorded responses (tickers only; recorded 2026-11-29) ---------------------------
import json  # noqa: E402
from pathlib import Path  # noqa: E402

RECORDED = json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())


def recorded(ticker):
    return RECORDED.get(ticker)


def test_recorded_berkshire_resolves_from_every_broker_form():
    p = YFinanceProvider(recorded)
    for form in ("BRKB", "BRK.B", "BRK/B"):
        s = p.security(form)
        assert s and s.ticker == "BRK-B" and s.sector == "Financial Services"
    assert p.calls == 1


def test_recorded_funds_with_and_without_category():
    p = YFinanceProvider(recorded)
    assert p.fund("VTI").category
    no_cat = [t for t in ("DVHIX", "ORNYX", "QLERX", "XPMSX") if p.fund(t).category is None]
    assert no_cat == ["DVHIX", "ORNYX", "QLERX", "XPMSX"]  # returned as none, not guessed
    assert p.security("QPTRQ") is None  # the bank sweep is unknown to the provider
