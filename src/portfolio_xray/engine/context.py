"""Wiring: a classifier, accounts and the look-through machinery on top of an open repo.

Shared by the engine (which owns the database) and by `cli.make_context`, which opens the
database for a command that acts as the engine for its own length.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from ..accounts import Accounts, SaltStore
from ..classify.precedence import Classifier
from ..config import load_config, load_overrides
from ..db.repo import Repo
from ..freshness import Freshness
from ..paths import DataPaths
from ..providers.cache import CachedProvider
from ..providers.yfinance_provider import YFinanceProvider
from ..secrets import SecretStore

FIXTURE_ENV = "PORTFOLIO_PROVIDER_FIXTURE"  # tests: answer provider lookups from a recorded file
OFFLINE_ENV = "PORTFOLIO_HTTP_OFFLINE"  # tests: every outbound request is refused at once
DELAY_ENV = "PORTFOLIO_PROVIDER_DELAY"  # tests: seconds each provider lookup takes (a slow run)


@dataclass
class Context:
    repo: Repo
    accounts: Accounts
    classifier: Classifier
    data_dir: Path
    paths: DataPaths | None = None


def lookthrough_on(config) -> bool:
    """Look-through needs the SEC contact; without it the app stays at fund level."""
    return bool(config.sec_contact())


def wire_lookthrough(
    classifier: Classifier,
    repo: Repo,
    config,
    http=None,
    progress=None,
    figi_key: str | None = None,
) -> None:
    """Attach N-PORT look-through, OpenFIGI and the reference sets to a classifier."""
    from ..classify.lookthrough_parts import LeafClassifier
    from ..classify.reference_sets import ReferenceIndex
    from ..figi import FigiResolver
    from ..http import client_from_config
    from ..lookthrough import LookThrough
    from ..sec.nport import NPortStore
    from ..sec.tickers import TickerMap

    client = http or client_from_config(config, openfigi_key=figi_key)
    figi = FigiResolver(repo, client)
    fresh = classifier.provider.freshness  # one limit and one set of failures for the whole run
    nport = NPortStore(repo, client, freshness=fresh)
    tickers = TickerMap(repo, client, freshness=fresh)
    classifier.lookthrough = LookThrough(repo, nport, tickers, figi, progress=progress)
    classifier.reference = ReferenceIndex(repo)
    classifier.figi = figi
    classifier.leaf_classifier = LeafClassifier(
        repo, classifier.reference, classifier.provider.security
    )
    classifier.reference_builder = lambda cb=None: _build_reference(repo, nport, tickers, figi, cb)


def _build_reference(repo, nport, tickers, figi, progress=None) -> dict[str, int]:
    from ..classify.reference_sets import build_sets

    return build_sets(repo, nport, tickers, figi, progress=progress)


def build_context(
    paths: DataPaths,
    repo: Repo,
    salt: SaltStore | None = None,
    raw_fetch=None,
    http=None,
    progress=None,
) -> Context:
    """A context on an already-open repo. Raises `ConfigError` for an unreadable config."""
    root = paths.root
    if raw_fetch is None and os.environ.get(FIXTURE_ENV):
        raw_fetch = json.loads(Path(os.environ[FIXTURE_ENV]).read_text()).get
        if os.environ.get(DELAY_ENV):
            import time

            fast, delay = raw_fetch, float(os.environ[DELAY_ENV])
            raw_fetch = lambda t: (time.sleep(delay), fast(t))[1]  # noqa: E731
    config = load_config(paths.config_file)
    overrides = load_overrides(paths.overrides_file)
    if http is None and os.environ.get(OFFLINE_ENV):
        from ..http import HttpClient, NotRecorded, Recorder

        class Refusing(HttpClient):
            def _send(self, method, url, params, body):
                raise NotRecorded(f"offline: {method} {url}")

        http = Refusing(mode="replay", recorder=Recorder(paths.root / ".no-recordings"))
    provider = CachedProvider(
        YFinanceProvider(raw_fetch, aliases=overrides.aliases),
        repo,
        aliases=overrides.aliases,
        freshness=Freshness(config.lookup_max_age_days),
    )
    classifier = Classifier(provider, overrides, config, repo=repo)
    classifier.progress = progress
    if lookthrough_on(config):
        # an injected salt (tests) means no keychain lookups; the environment key still counts
        key = salt.openfigi_key() if isinstance(salt, SecretStore) else None
        if key is None and salt is None:
            key = SecretStore(root).openfigi_key()
        key = key or os.environ.get("OPENFIGI_API_KEY", "").strip() or None
        wire_lookthrough(classifier, repo, config, http, progress, figi_key=key)
    return Context(repo, Accounts(repo, salt or SecretStore(root), config), classifier, root, paths)
