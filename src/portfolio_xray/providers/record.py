"""Record provider responses as a fixture. Sends tickers only, one at a time.

    uv run python -m portfolio_xray.providers.record OUT.json TICKER [TICKER ...]
    uv run python -m portfolio_xray.providers.record OUT.json --from-files FILE [FILE ...]

`--from-files` reads the symbols out of broker exports with the plugins; nothing else from
the files (no account numbers, no values) is used or sent.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .base import ProviderError
from .symbols import normalize_symbol
from .yfinance_provider import fetch_raw_yfinance


def symbols_from_files(paths: list[Path]) -> list[str]:
    from .. import sources

    out: set[str] = set()
    for p in paths:
        cls = sources.detect(p)
        if cls is None:
            raise SystemExit(f"{p.name}: format not recognised")
        for st in cls.parse(p):
            for pos in st.positions:
                t = normalize_symbol(pos.symbol)
                if t:
                    out.add(t)
    return sorted(out)


def record(tickers: list[str], out: Path, pause: float = 0.0) -> dict:
    existing = json.loads(out.read_text()) if out.exists() else {}
    for i, t in enumerate(tickers, 1):
        if t in existing:
            continue
        try:
            existing[t] = fetch_raw_yfinance(t)  # None = Yahoo does not know it
        except ProviderError as e:
            print(f"{t}: transient error, not recorded ({e})", file=sys.stderr)
            continue
        print(f"{i}/{len(tickers)} {t}", flush=True)
        time.sleep(pause)
        out.write_text(json.dumps(existing, indent=1, sort_keys=True))
    return existing


if __name__ == "__main__":
    out, *rest = sys.argv[1:]
    if rest and rest[0] == "--from-files":
        tickers = symbols_from_files([Path(x) for x in rest[1:]])
    else:
        tickers = [normalize_symbol(t) for t in rest]
    record(tickers, Path(out))
