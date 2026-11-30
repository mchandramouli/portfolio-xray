"""Shared offline world for Phase 2 tests: recorded filings, recorded FIGI answers, recorded
provider answers. Nothing here reaches the network."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from portfolio_xray.classify.precedence import Classifier
from portfolio_xray.classify.reference_sets import SET_FUNDS, ReferenceIndex, build_sets
from portfolio_xray.config import Config, Overrides
from portfolio_xray.db.connection import connect
from portfolio_xray.db.migrate import migrate
from portfolio_xray.db.repo import Repo
from portfolio_xray.figi import FigiResolver
from portfolio_xray.http import HttpClient, Recorder, Response
from portfolio_xray.lookthrough import LookThrough
from portfolio_xray.providers.cache import CachedProvider
from portfolio_xray.providers.yfinance_provider import YFinanceProvider
from portfolio_xray.sec.nport import NPortStore, parse_nport, store
from portfolio_xray.sec.tickers import TickerMap

FIX = Path(__file__).parent / "fixtures"
NOT_FOUND = {"warning": "No identifier found."}


def read(path: Path) -> bytes:
    b = path.read_bytes()
    return gzip.decompress(b) if path.suffix == ".gz" else b


class StubFigi:
    """OpenFIGI answers from every recorded fixture; anything else is 'not found'."""

    def __init__(self):
        cusip: dict = {}
        for name in ("voo", "reference", "bonds"):
            cusip.update(json.loads((FIX / "figi" / f"{name}.json").read_text()))
        for c, a in zip(
            ["921909602", "92203C105", "92211J308", "922908355"],
            json.loads((FIX / "figi" / "vffvx_children.json").read_text()),
            strict=True,
        ):
            cusip[c] = a
        self.by = {
            "ID_CUSIP": cusip,
            "ID_ISIN": json.loads((FIX / "figi" / "voo31_isin.json").read_text()),
            "TICKER": {},
        }
        self.requests = 0

    def post_json(self, url, body):
        self.requests += 1
        out = [self.by[j["idType"]].get(j["idValue"], NOT_FOUND) for j in body]
        return Response(200, json.dumps(out).encode())


def filings() -> dict[str, Path]:
    return {
        "S000002839": FIX / "nport" / "VOO_S000002839_2026-09-30.xml",
        "S000029700": FIX / "nport" / "VFFVX_S000029700_2026-09-30.xml",
        **{
            p.name.split("_")[1]: p
            for p in sorted((FIX / "nport").glob("*.xml*"))
            if p.name.split("_")[1][:1] == "S"
        },
    }


_TEMPLATES: dict[tuple, bytes] = {}


def _wire(repo: Repo):
    offline = HttpClient(mode="replay", recorder=Recorder(Path("/nonexistent")))
    stub = StubFigi()
    figi = FigiResolver(repo, stub, sleep=lambda s: None)
    nport, tickers = NPortStore(repo, offline), TickerMap(repo, offline)
    holdings = json.loads((FIX / "yfinance" / "holdings.json").read_text())
    holdings.update(json.loads((FIX / "yfinance" / "phase2_funds.json").read_text()))
    holdings.update(json.loads((FIX / "yfinance" / "phase2_cases.json").read_text()))
    holdings["SYNTHC"] = holdings["VOO"]  # a stand-in fund for the synthetic collateral filing
    provider = CachedProvider(YFinanceProvider(holdings.get), repo)
    lt = LookThrough(repo, nport, tickers, figi)
    clf = Classifier(
        provider, Overrides(), Config(), lookthrough=lt, reference=ReferenceIndex(repo),
        figi=figi, repo=repo,
    )  # fmt: skip
    return clf, stub, nport, tickers, figi


def build_world(*, reference: bool = True, extra_filings: dict[str, Path] | None = None):
    """(repo, classifier, stub) with all recorded filings loaded and reference sets built.

    The expensive part (parsing filings, building reference sets) runs once per process; every
    call gets its own copy of that database.
    """
    key = (reference, tuple(sorted((extra_filings or {}).items())))
    if key not in _TEMPLATES:
        conn = connect(":memory:")
        migrate(conn)
        repo = Repo(conn)
        sample = json.loads((FIX / "sec" / "company_tickers_mf_sample.json").read_text())
        repo.replace_funds([(r[3], str(r[0]).zfill(10), r[1], r[2]) for r in sample["data"]])
        for sid, path in {**filings(), **(extra_filings or {})}.items():
            store(repo, parse_nport(read(path)), f"acc-{sid}")
        _clf, _stub, nport, tickers, figi = _wire(repo)
        if reference:
            build_sets(repo, nport, tickers, figi)
        _TEMPLATES[key] = bytes(conn.serialize())
    conn = connect(":memory:")
    conn.deserialize(_TEMPLATES[key])
    repo = Repo(conn)
    clf, stub, *_ = _wire(repo)
    return repo, clf, stub


__all__ = ["SET_FUNDS", "build_world", "read", "StubFigi", "filings"]
