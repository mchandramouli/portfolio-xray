"""manual -> proxy -> (lookthrough, Phase 2) -> fund_level -> heuristic -> unclassified.

`classify_position` returns weighted parts that sum to 1. Every position gets at least one
part, so no holding is ever dropped. The classifier reads the provider through the cache and
never fetches anything itself.
"""

from __future__ import annotations

from datetime import date

from ..config import Config, Overrides
from ..models import UNKNOWN, AssetClass, Method, Position, SecurityType
from ..providers.base import SecurityDataProvider
from ..providers.symbols import normalize_symbol, ticker_security_id
from . import bonds, equity, fund_level
from .common import Classification, Part
from .equity import US_LABEL
from .lookthrough_parts import LeafClassifier
from .overrides import manual_parts
from .reference_sets import ReferenceIndex, breakpoints, cap_from_breakpoints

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
        *,
        lookthrough=None,  # lookthrough.LookThrough; None = Phase 1 behaviour (fund level only)
        reference: ReferenceIndex | None = None,
        figi=None,  # figi.FigiResolver, for directly held bonds
        repo=None,
    ):
        self.provider = provider
        self.overrides = overrides or Overrides()
        self.config = config or Config()
        self.lookthrough, self.reference, self.figi, self.repo = lookthrough, reference, figi, repo
        self.leaf_classifier = (
            LeafClassifier(repo, reference, provider.security) if repo is not None else None
        )
        self.reference_builder = None  # set by cli.wire_lookthrough
        self._reference_checked = False
        self.progress = None  # callable(stage, done, total) for slow steps, set by the caller
        self.activity = None  # callable(text): what is being done now (tickers and ids only)
        self.lookthrough_notes: list[str] = []  # warnings from the last look-through
        self.flagged: set[str] = set()  # tickers whose Other/Derivatives share is over 10%

    def new_run(self) -> None:
        """Start with no memory of earlier failures: used by every save from the page, whose
        classifier lives for many saves."""
        getattr(self.provider, "new_run", lambda: None)()
        if self.lookthrough is not None:
            self.lookthrough.new_run()
        self.lookthrough_notes.clear()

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
                return self._fund(p, ticker, fund, alt, as_of)
            sec = self.provider.security(ticker)
            if sec is not None and sec.security_type == "EQUITY":
                sid = ticker_security_id(p.symbol, self.aliases)
                return Classification((self._direct_stock(sec, p.description, sid),))
            if alt:  # a trust the provider does not know (e.g. a gold or crypto trust)
                return Classification((self._alt_part(p, alt, "symbol table or description"),))

        direct = bonds.direct_bond_part(p, as_of, self.config.cd_short_as_cash)
        if direct is None or direct.bond_type == UNKNOWN:
            via_figi = self._bond_from_figi(p, as_of)  # OpenFIGI refines a type the text lacks
            if via_figi is not None:
                return Classification((via_figi,))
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

    def ensure_reference(self) -> None:
        """Build the reference sets once, the first time a stock or fund needs them. Slow on a
        cold start (about 17 minutes without an OpenFIGI key), so it reports progress."""
        if self._reference_checked or self.reference is None:
            return
        self._reference_checked = True
        if self.reference.has_sets or self.reference_builder is None:
            return
        cb = (lambda t, i, n: self.progress(f"reference set {t}", i, n)) if self.progress else None
        try:
            self.reference_builder(cb)
        except Exception as e:  # no sets means the Phase 1 heuristics; never a failed import
            self.lookthrough_notes.append(f"reference sets not built ({type(e).__name__})")
        self.reference.reset()

    def _direct_stock(self, sec, description: str, sid: str):
        """A directly held stock. With reference sets: region from US membership, cap and style
        from the sets, breakpoints from the sets. Without them: the Phase 1 heuristic."""
        from dataclasses import replace

        self.ensure_reference()
        part = equity.stock_part(sec, description, sid)
        # the same company held directly and through a fund must share one ID (top names)
        figi_id = self._figi_id_of(sec.ticker) if self.figi is not None else None
        if figi_id:
            part = replace(part, security_id=figi_id)
        if self.reference is None or not self.reference.has_sets:
            return part
        pl = self.reference.placement(figi_id) if figi_id else None
        if pl is None or not (pl.us or pl.cap != UNKNOWN):
            return part  # not in any reference set: keep the provider-based answer
        cap = pl.cap
        if cap == UNKNOWN:
            cap = cap_from_breakpoints(sec.market_cap, *breakpoints(self.repo))
        return replace(
            part, asset_class=AssetClass.US_EQUITY.value if pl.us else part.asset_class,
            region="US" if pl.us else part.region,
            market_type=US_LABEL if pl.us else part.market_type,
            method=Method.REFERENCE,
            cap=cap if cap != UNKNOWN else part.cap,
            style=pl.style if pl.style != UNKNOWN else part.style,
            note="region, cap and style from reference sets" if pl.us else part.note,
        )  # fmt: skip

    def _figi_id_of(self, ticker: str | None) -> str | None:
        """The share-class FIGI of a US ticker, from what OpenFIGI has already told us."""
        if not ticker or self.repo is None:
            return None
        r = self.repo.conn.execute(
            "SELECT security_id FROM securities WHERE ticker = ? AND security_id LIKE 'BBG%' "
            "LIMIT 1", (ticker,),
        ).fetchone()  # fmt: skip
        if r:
            return r[0]
        if self.figi is None:
            return None
        try:
            return self.figi.resolve_tickers([ticker]).get(ticker)
        except Exception:
            return None

    def _bond_from_figi(self, p: Position, as_of: date) -> Part | None:
        if self.figi is None or not p.cusip or p.symbol:
            return None
        try:
            info = self.figi.bond_info(p.cusip)
        except Exception:
            return None
        if not info:
            return None
        return bonds.direct_bond_from_figi(p, info[0], info[1], as_of)

    def _lookthrough(self, p: Position, ticker: str, fund, as_of: date) -> Classification | None:
        """Rows from the fund's N-PORT filing; None when there is no usable filing."""
        if self.lookthrough is None or self.leaf_classifier is None:
            return None
        self.ensure_reference()
        try:
            res = self.lookthrough.expand_ticker(ticker, as_of)
        except Exception as e:  # a bad filing never loses the holding: fall back to fund level
            self.lookthrough_notes.append(f"{ticker}: look-through failed ({type(e).__name__})")
            return None
        if res is None:
            return None
        self.lookthrough_notes.extend(res.warnings)
        if res.other_flagged:
            self.flagged.add(ticker)
        sid = ticker_security_id(p.symbol, self.aliases)
        self.leaf_classifier.progress = self.progress
        parts = self.leaf_classifier.parts(res, fund, fund.name or p.description, sid)
        return Classification(tuple(parts))

    def keeps_whole(self, p: Position) -> bool:
        """True when this held position is never looked through: the same early exits and the
        same fund-category rule `classify_position` applies, judged from what is stored (no
        request). A fund with no stored profile (class not known yet) is not kept whole."""
        if p.flag == "non_ordinary":
            return True
        ov = self.overrides.find(p.symbol, p.cusip, p.description)
        if ov is not None:
            return bool(ov.rows)  # a proxy is classified through the proxy's own position
        if bonds.is_money_market(p) or bonds.is_private_markets(p):
            return True
        ticker = normalize_symbol(p.symbol, self.aliases)
        sid = ticker_security_id(p.symbol, self.aliases) if ticker else None
        row = self.repo.get_fund_profile(sid.removeprefix("TICKER:")) if sid and self.repo else None
        if row is None:
            return False
        cat = fund_level.lookup_category(row["category"])
        return skips_lookthrough(cat, fund_level.alt_type_from_text(p.symbol, p.description))

    def _fund(
        self, p: Position, ticker: str, fund, alt: str | None, as_of: date | None = None
    ) -> Classification:
        cat = fund_level.lookup_category(fund.category)
        sid = ticker_security_id(p.symbol, self.aliases)
        name = fund.name or p.description
        if cat is None and alt:
            return Classification((self._alt_part(p, alt, "symbol table"),))
        if not skips_lookthrough(cat, alt) and as_of is not None:
            lt = self._lookthrough(p, ticker, fund, as_of)
            if lt is not None:
                return lt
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
            failed = getattr(self.provider, "failed_lookup", lambda t: False)
            if failed(normalize_symbol(ov.proxy, self.aliases) or ov.proxy):
                return unclassified(
                    p, f"proxy {ov.proxy} could not be looked up just now (the data source did "
                    "not answer); it is tried again on the next run or save"
                )  # fmt: skip
            return unclassified(p, f"proxy {ov.proxy} could not be classified: {res.review_reason}")
        parts = tuple(
            Part(
                **{
                    **part.__dict__,
                    # a fund-level row names the proxy fund, which is not this holding's security
                    "security_id": None if part.method == Method.FUND_LEVEL else part.security_id,
                    "method": Method.PROXY,
                    "note": f"proxy {ov.proxy}",
                    "estimate": ov.status == "estimate" or part.estimate,
                }
            )
            for part in res.parts
        )
        return Classification(parts)


def skips_lookthrough(cat, alt: str | None) -> bool:
    """Alternatives and cash funds are never looked through (design). With no category, a fund
    the symbol table or its name marks as an alternative is kept whole too. The one place this
    is decided: `_fund` and the refresh step both ask it."""
    if cat is None:
        return bool(alt)
    return cat.kind in ("alt", "cash")


def security_type_hint(p: Position) -> SecurityType | None:
    return p.security_type
