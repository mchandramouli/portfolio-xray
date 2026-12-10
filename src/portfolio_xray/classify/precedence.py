"""manual -> proxy -> (lookthrough, Phase 2) -> fund_level -> heuristic -> unclassified.

`classify_position` returns weighted parts that sum to 1. Every position gets at least one
part, so no holding is ever dropped. The classifier reads the provider through the cache and
never fetches anything itself.
"""

from __future__ import annotations

from datetime import date

from ..config import Config, Overrides
from ..models import AssetClass, Method, Position, SecurityType
from ..providers.base import SecurityDataProvider
from ..providers.symbols import normalize_symbol, ticker_security_id
from . import bonds, equity, fund_level
from .common import Classification, Part
from .overrides import manual_parts

FUND_QUOTE_TYPES = {"ETF", "MUTUALFUND"}
MAX_PROXY_DEPTH = 3


def unclassified(p: Position, reason: str) -> Classification:
    part = Part(1.0, AssetClass.UNCLASSIFIED.value, Method.UNCLASSIFIED, p.description, note=reason)
    return Classification((part,), review_reason=reason)


def _other(p: Position, reason: str) -> Classification:
    return Classification(
        (Part(1.0, AssetClass.OTHER.value, Method.HEURISTIC, p.description, note=reason),)
    )


class Classifier:
    def __init__(
        self,
        provider: SecurityDataProvider,
        overrides: Overrides | None = None,
        config: Config | None = None,
    ):
        self.provider = provider
        self.overrides = overrides or Overrides()
        self.config = config or Config()

    @property
    def aliases(self) -> dict[str, str]:
        return self.overrides.aliases

    # --- entry point ---------------------------------------------------------------
    def classify_position(self, p: Position, as_of: date, _depth: int = 0) -> Classification:
        # Rows the screening step flagged are never classified from their text.
        if p.flag == "non_ordinary":
            return _other(p, "not an ordinary long holding; kept at reported value")

        ov = self.overrides.find(p.symbol, p.cusip, p.description)
        if ov is not None:
            return self._from_override(p, ov, as_of, _depth)

        if bonds.is_money_market(p):
            return Classification((bonds.cash_part(p, "money market or sweep"),))
        if bonds.is_private_markets(p):
            return Classification((bonds.private_part(p),))

        ticker = normalize_symbol(p.symbol, self.aliases)
        alt = fund_level.alt_type_from_text(p.symbol, p.description)

        if ticker:
            fund = self.provider.fund(ticker)
            if fund is not None:
                return self._fund(p, ticker, fund, alt)
            sec = self.provider.security(ticker)
            if sec is not None and sec.security_type == "EQUITY":
                sid = ticker_security_id(p.symbol, self.aliases)
                return Classification((equity.stock_part(sec, p.description, sid),))
            if alt:  # a trust the provider does not know (e.g. a gold or crypto trust)
                return Classification((self._alt_part(p, alt, "symbol table or description"),))

        direct = bonds.direct_bond_part(p, as_of, self.config.cd_short_as_cash)
        if direct is not None:
            return Classification((direct,))
        if alt:
            return Classification((self._alt_part(p, alt, "description"),))
        if ticker:
            return unclassified(p, "provider does not know this symbol")
        return unclassified(p, "no symbol; add an override or a proxy")

    # --- pieces ----------------------------------------------------------------------
    def _alt_part(self, p: Position, alt: str, why: str) -> Part:
        return Part(
            1.0, AssetClass.ALTERNATIVES.value, Method.HEURISTIC, p.description,
            alt_type=alt, note=f"alternatives from {why}",
        )  # fmt: skip

    def _fund(self, p: Position, ticker: str, fund, alt: str | None) -> Classification:
        cat = fund_level.lookup_category(fund.category)
        sid = ticker_security_id(p.symbol, self.aliases)
        name = fund.name or p.description
        if cat is None and alt:
            return Classification((self._alt_part(p, alt, "symbol table"),))
        if cat is None:
            why = (
                "fund has no category from the provider"
                if not fund.category
                else f"fund category {fund.category!r} is not in the lookup table"
            )
            return unclassified(p, why)
        if cat.kind == "alt":
            part = Part(
                1.0, AssetClass.ALTERNATIVES.value, Method.FUND_LEVEL, name, security_id=sid,
                alt_type=cat.alt_type, note=f"category {fund.category}",
            )  # fmt: skip
            return Classification((part,))
        if cat.kind == "cash":
            part = Part(1.0, AssetClass.CASH.value, Method.FUND_LEVEL, name, security_id=sid)
            return Classification((part,))
        if cat.kind == "mixed":
            return unclassified(
                p, f"category {fund.category!r} mixes US and international; needs look-through"
            )
        parts = fund_level.fund_level_parts(fund, cat, name, sid, note=f"category {fund.category}")
        return Classification(tuple(parts))

    def _from_override(self, p: Position, ov, as_of: date, depth: int) -> Classification:
        if ov.rows:
            return Classification(tuple(manual_parts(ov, p.description)))
        if depth >= MAX_PROXY_DEPTH:
            return unclassified(p, f"proxy chain too deep at {ov.proxy}")
        proxy_pos = Position(
            description=f"proxy {ov.proxy}", market_value=p.market_value, symbol=ov.proxy
        )
        inner = self.overrides.find(ov.proxy, None, None)
        if inner is not None and inner.proxy == (p.symbol or "").upper():
            return unclassified(p, "proxy loop")
        res = self.classify_position(proxy_pos, as_of, depth + 1)
        if res.review_reason:
            return unclassified(p, f"proxy {ov.proxy} could not be classified: {res.review_reason}")
        parts = tuple(
            Part(
                **{
                    **part.__dict__,
                    "method": Method.PROXY,
                    "note": f"proxy {ov.proxy}",
                    "estimate": ov.status == "estimate" or part.estimate,
                }
            )
            for part in res.parts
        )
        return Classification(parts)


def security_type_hint(p: Position) -> SecurityType | None:
    return p.security_type
