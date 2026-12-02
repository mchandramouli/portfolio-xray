"""Loads and validates data/config/config.yaml and overrides.yaml."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .models import AssetClass

KEEP_PROCESSED = {"none", "90d", "all"}
STABLE_VALUE_AS = {"cash", "us_bonds"}
ALT_TYPES = {
    "Commodities", "Precious Metals", "Crypto", "Long-Short / Market Neutral",
    "Managed Futures", "Multistrategy",
}  # fmt: skip
OVERRIDE_STATUS = {"confirmed", "estimate"}
DIMENSIONS = ("region", "market_type", "cap", "style", "sector", "bond_type", "maturity_bucket")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    keep_processed: str = "90d"
    stale_account_days: int = 45
    lookup_max_age_days: int = 90  # age after which a stored lookup is asked for again
    mixed_dates_days: int = 14
    drop_guard_pct: float = 25.0
    cd_short_as_cash: bool = False
    stable_value_as: str = "cash"
    sec_user_agent: str | None = None
    llm_enabled: bool = False

    def sec_contact(self) -> str | None:
        """The SEC contact: config first, then the SEC_USER_AGENT environment variable."""
        return self.sec_user_agent or os.environ.get("SEC_USER_AGENT") or None


@dataclass(frozen=True)
class OverrideRow:
    asset_class: str
    weight: float = 1.0
    region: str | None = None
    market_type: str | None = None
    cap: str | None = None
    style: str | None = None
    sector: str | None = None
    bond_type: str | None = None
    maturity_bucket: str | None = None
    alt_type: str | None = None


@dataclass(frozen=True)
class Override:
    key: str  # symbol | cusip | description
    value: str  # matched case-insensitively
    proxy: str | None = None
    rows: tuple[OverrideRow, ...] = ()
    status: str = "confirmed"  # confirmed | estimate


@dataclass(frozen=True)
class Overrides:
    items: tuple[Override, ...] = ()
    aliases: dict[str, str] = field(default_factory=dict)  # broker symbol -> canonical symbol

    def find(
        self, symbol: str | None, cusip: str | None, description: str | None
    ) -> Override | None:
        """Most specific match first: symbol, then CUSIP, then description."""
        probes = (("symbol", symbol), ("cusip", cusip), ("description", description))
        for key, val in probes:
            if not val:
                continue
            for o in self.items:
                if o.key == key and o.value == val.strip().upper():
                    return o
        return None


def _load_yaml(path: Path | None) -> dict[str, Any]:
    if path is None or not Path(path).exists():
        return {}
    try:
        data = yaml.safe_load(Path(path).read_text()) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: invalid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


def _int(data: dict, key: str, default: int, minimum: int = 0) -> int:
    v = data.get(key, default)
    if isinstance(v, bool) or not isinstance(v, int) or v < minimum:
        raise ConfigError(f"{key}: expected an integer >= {minimum}, got {v!r}")
    return v


def load_config(path: Path | None) -> Config:
    data = _load_yaml(path)
    known = set(Config.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"unknown config keys: {sorted(unknown)}")
    d = Config()
    keep = data.get("keep_processed", d.keep_processed)
    if keep not in KEEP_PROCESSED:
        raise ConfigError(f"keep_processed must be one of {sorted(KEEP_PROCESSED)}, got {keep!r}")
    sv = data.get("stable_value_as", d.stable_value_as)
    if sv not in STABLE_VALUE_AS:
        raise ConfigError(f"stable_value_as must be one of {sorted(STABLE_VALUE_AS)}, got {sv!r}")
    pct = data.get("drop_guard_pct", d.drop_guard_pct)
    if isinstance(pct, bool) or not isinstance(pct, int | float) or not 0 < pct <= 100:
        raise ConfigError(f"drop_guard_pct must be in (0, 100], got {pct!r}")
    for flag in ("cd_short_as_cash", "llm_enabled"):
        if flag in data and not isinstance(data[flag], bool):
            raise ConfigError(f"{flag} must be true or false")
    ua = data.get("sec_user_agent")
    if ua is not None and (not isinstance(ua, str) or not ua.strip()):
        raise ConfigError("sec_user_agent must be a non-empty string")
    return Config(
        keep_processed=keep,
        stale_account_days=_int(data, "stale_account_days", d.stale_account_days, 1),
        lookup_max_age_days=_int(data, "lookup_max_age_days", d.lookup_max_age_days, 1),
        mixed_dates_days=_int(data, "mixed_dates_days", d.mixed_dates_days, 0),
        drop_guard_pct=float(pct),
        cd_short_as_cash=data.get("cd_short_as_cash", d.cd_short_as_cash),
        stable_value_as=sv,
        sec_user_agent=ua.strip() if ua else None,
        llm_enabled=data.get("llm_enabled", d.llm_enabled),
    )


def _override_row(raw: Any, where: str) -> OverrideRow:
    if not isinstance(raw, dict) or "asset_class" not in raw:
        raise ConfigError(f"{where}: each row needs an asset_class")
    allowed = set(OverrideRow.__dataclass_fields__)
    if set(raw) - allowed:
        raise ConfigError(f"{where}: unknown fields {sorted(set(raw) - allowed)}")
    if raw["asset_class"] not in {a.value for a in AssetClass}:
        raise ConfigError(f"{where}: unknown asset_class {raw['asset_class']!r}")
    w = raw.get("weight", 1.0)
    if isinstance(w, bool) or not isinstance(w, int | float) or w <= 0:
        raise ConfigError(f"{where}: weight must be > 0")
    if raw.get("alt_type") and raw["alt_type"] not in ALT_TYPES:
        raise ConfigError(f"{where}: unknown alt_type {raw['alt_type']!r}")
    return OverrideRow(**{**raw, "weight": float(w)})


def parse_override(raw: Any, where: str = "override") -> Override:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping")
    match = raw.get("match")
    if not isinstance(match, dict) or len(match) != 1:
        raise ConfigError(f"{where}: match needs exactly one of symbol, cusip, description")
    ((key, value),) = match.items()
    if key not in ("symbol", "cusip", "description") or not isinstance(value, str):
        raise ConfigError(f"{where}: match key must be symbol, cusip or description")
    proxy, rows = raw.get("proxy"), raw.get("rows")
    if bool(proxy) == bool(rows):
        raise ConfigError(f"{where}: give exactly one of proxy or rows")
    if proxy is not None and not isinstance(proxy, str):
        raise ConfigError(f"{where}: proxy must be a ticker")
    status = raw.get("status", "confirmed")
    if status not in OVERRIDE_STATUS:
        raise ConfigError(f"{where}: status must be confirmed or estimate, got {status!r}")
    parsed = tuple(_override_row(r, f"{where}.rows[{j}]") for j, r in enumerate(rows or []))
    return Override(
        key, value.strip().upper(), proxy.strip().upper() if proxy else None, parsed, status
    )


def parse_overrides(data: dict[str, Any]) -> Overrides:
    unknown = set(data) - {"overrides", "aliases"}
    if unknown:
        raise ConfigError(f"unknown overrides keys: {sorted(unknown)}")
    listed = data.get("overrides") or []
    if not isinstance(listed, list):
        raise ConfigError("overrides must be a list")
    items = tuple(parse_override(raw, f"overrides[{i}]") for i, raw in enumerate(listed))
    aliases = data.get("aliases") or {}
    if not isinstance(aliases, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in aliases.items()
    ):
        raise ConfigError("aliases must map symbol to symbol")
    return Overrides(items, {k.upper(): v.upper() for k, v in aliases.items()})


def load_overrides(path: Path | None) -> Overrides:
    return parse_overrides(_load_yaml(path))


def default_paths(root: Path) -> tuple[Path, Path]:
    cfg = root / "data" / "config"
    return cfg / "config.yaml", cfg / "overrides.yaml"
