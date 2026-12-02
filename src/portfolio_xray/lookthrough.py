"""Look-through: a fund's filing becomes leaves that sum to exactly 100%.

Per filing row (weights are already normalized over included + other rows, collateral excluded):
- other (derivative element, or payoff not Long) -> one netted "Other/Derivatives" leaf per fund
- STIV / repurchase agreements (a fund's cash sweep) -> one Cash leaf per fund, never looked through
- issuer category RF (a registered fund) -> expanded through the child fund's own latest filing,
  depth limit 3; a child with no ticker, no filing, or that cannot be looked up for any reason
  stays a leaf (`unresolved_fund`) and the parent is still looked through
- equity -> one leaf per security (share-class FIGI). Names outside the resolved set are grouped
  per country into a `tail` leaf and classified at fund level later
- debt -> never one by one: grouped by bond type, maturity bucket and region
- anything else -> `misc`

Each leaf carries `data_as_of`, the period of the filing it came from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from .classify import bonds
from .db.repo import Repo
from .figi import FigiResolver, is_equity
from .models import UNKNOWN
from .sec.nport import FilingNotFound, NPortStore
from .sec.tickers import TickerMap

MAX_DEPTH = 3
COVERAGE = 0.95  # resolve the names making up this share of a fund's equity dollars
CASH_CATEGORIES = {"STIV", "RA"}
Progress = Callable[[str, int, int], None]


@dataclass(frozen=True)
class Leaf:
    kind: str  # stock | tail | bond | cash | other | misc | unresolved_fund
    weight: float
    data_as_of: str
    series_id: str  # the fund whose filing this row came from
    name: str
    security_id: str | None = None
    country: str | None = None  # N-PORT country code
    bond_type: str | None = None
    maturity_bucket: str | None = None
    region: str | None = None  # bonds: US | International | Unknown
    count: int = 1  # names behind a tail leaf


@dataclass
class LookThroughResult:
    series_id: str
    leaves: list[Leaf]
    sources: dict[str, str] = field(default_factory=dict)  # series_id -> period date used
    warnings: list[str] = field(default_factory=list)
    other_flagged: list[str] = field(default_factory=list)  # series with |Other| > 10%

    @property
    def total_weight(self) -> float:
        return sum(lf.weight for lf in self.leaves)


def names_to_resolve(rows: list[dict], coverage: float = COVERAGE) -> list[dict]:
    """Equity rows covering `coverage` of the fund's equity weight, plus every child fund."""
    funds = [r for r in rows if r["issuer_category"] == "RF" and is_equity(r)]
    eq = [
        r for r in rows
        if is_equity(r) and r["issuer_category"] != "RF" and (r["weight"] or 0) > 0
        and r["bucket"] == "included"
    ]  # fmt: skip
    eq.sort(key=lambda r: -r["weight"])
    need = coverage * sum(r["weight"] for r in eq)
    chosen, acc = [], 0.0
    for r in eq:
        if acc >= need:
            break
        chosen.append(r)
        acc += r["weight"]
    return funds + chosen


class LookThrough:
    def __init__(
        self,
        repo: Repo,
        nport: NPortStore,
        tickers: TickerMap,
        figi: FigiResolver,
        *,
        coverage: float = COVERAGE,
        progress: Progress | None = None,
    ):
        self.repo, self.nport, self.tickers, self.figi = repo, nport, tickers, figi
        self.coverage, self.progress = coverage, progress
        self._memo: dict[tuple[str, date | None], LookThroughResult | None] = {}
        self.activity: Callable[[str], None] | None = None  # set by sync

    def forget_expansions(self) -> None:
        """Drop the remembered expansions: one that found no filing is looked at again."""
        self._memo.clear()

    def new_run(self) -> None:
        self.forget_expansions()
        self.tickers.new_run()
        self.nport.new_run()

    # --- public ------------------------------------------------------------------------
    def expand_ticker(self, ticker: str, as_of: date | None = None) -> LookThroughResult | None:
        """None when the ticker has no SEC series or no filing (the caller falls back to fund
        level)."""
        fs = self.tickers.lookup(ticker)
        if fs is None:
            return None
        key = (fs.series_id, as_of)
        if key not in self._memo:  # one expansion per fund and date, however many accounts hold it
            self.nport.label, self.nport.activity = ticker, self.activity
            if self.activity:
                self.activity(f"Looking through {ticker}...")
            try:
                self._memo[key] = self.expand(fs.series_id, fs.cik, as_of)
            except FilingNotFound:
                self._memo[key] = None
        return self._memo[key]

    def expand(self, series_id: str, cik: str, as_of: date | None = None) -> LookThroughResult:
        res = LookThroughResult(series_id, [])
        leaves = self._expand(series_id, cik, as_of, 1.0, 0, (series_id,), res)
        res.leaves = self._merge(leaves)
        total = res.total_weight
        if total <= 0:
            raise ValueError(f"series {series_id}: weights do not sum to a positive number")
        if abs(total - 1.0) > 1e-6:
            res.warnings.append(f"weights summed to {total:.6f}; rescaled to 1")
        res.leaves = [_scaled(lf, 1.0 / total) for lf in res.leaves]
        return res

    # --- one filing --------------------------------------------------------------------
    def _expand(
        self,
        series_id: str,
        cik: str,
        as_of: date | None,
        scale: float,
        depth: int,
        path: tuple[str, ...],
        res: LookThroughResult,
    ) -> list[Leaf]:
        filing = self.nport.ensure(series_id, cik, as_of)
        period = filing["period_date"]
        res.sources[series_id] = period
        rows = [dict(r) for r in self.repo.holdings_of(filing["filing_id"])]
        if any(r["weight"] is None and r["bucket"] != "lending_collateral" for r in rows):
            raise ValueError(f"series {series_id}: filing has no usable weights")
        self._resolve(series_id, filing["filing_id"], rows)

        leaves: list[Leaf] = []
        other_w = cash_w = 0.0
        for r in rows:
            w = r["weight"]
            if r["bucket"] == "lending_collateral" or w is None:
                continue
            if r["bucket"] == "other":
                other_w += w
            elif r["asset_category"] in CASH_CATEGORIES:
                cash_w += w
            elif r["issuer_category"] == "RF" and is_equity(r):
                leaves += self._child(r, w, period, series_id, as_of, scale, depth, path, res)
            elif is_equity(r):
                leaves.append(self._stock(r, w * scale, period, series_id))
            elif r["asset_category"] in bonds.DEBT_CATEGORIES:
                leaves.append(self._bond(r, w * scale, period, series_id))
            else:
                leaves.append(Leaf("misc", w * scale, period, series_id, r["name"]))
        if cash_w:
            leaves.append(Leaf("cash", cash_w * scale, period, series_id, "Cash and short-term"))
        if other_w:
            leaves.append(Leaf("other", other_w * scale, period, series_id, "Other/Derivatives"))
            if abs(other_w) > 0.10 and depth == 0:
                res.other_flagged.append(series_id)
        return leaves

    def _resolve(self, series_id: str, filing_id: int, rows: list[dict]) -> None:
        pick = names_to_resolve(rows, self.coverage)
        todo = [r for r in pick if not r["security_id"]]
        if not todo:
            return
        cb = (
            (lambda i, n: self.progress(f"{series_id} identifiers", i, n))
            if self.progress
            else None
        )
        found = self.figi.resolve_rows(todo, cb)
        hits = {k: v for k, v in found.items() if v}
        self.repo.set_holding_securities(filing_id, hits)
        self.repo.commit()
        for r in rows:
            if r["line_no"] in hits:
                r["security_id"] = hits[r["line_no"]]

    # --- row kinds ---------------------------------------------------------------------
    def _stock(self, r: dict, w: float, period: str, series: str) -> Leaf:
        if r["security_id"]:
            return Leaf("stock", w, period, series, r["name"], r["security_id"], r["country"])
        return Leaf("tail", w, period, series, "Other names", None, r["country"])

    def _bond(self, r: dict, w: float, period: str, series: str) -> Leaf:
        as_of = date.fromisoformat(period)
        return Leaf(
            "bond", w, period, series, "Bonds", None, r["country"],
            bonds.nport_bond_type(r["issuer_category"], r["asset_category"]),
            bonds.nport_maturity_bucket(r["asset_category"], r["maturity_date"], as_of),
            bonds.nport_bond_region(r["country"]),
        )  # fmt: skip

    def _child(self, r, w, period, series, as_of, scale, depth, path, res) -> list[Leaf]:
        stay = [Leaf("unresolved_fund", w * scale, period, series, r["name"], r["security_id"])]
        if depth >= MAX_DEPTH:
            res.warnings.append(f"{r['name']}: depth limit {MAX_DEPTH} reached")
            return stay
        ticker = None
        if r["security_id"]:
            sec = self.repo.get_security(r["security_id"])
            ticker = sec["ticker"] if sec else None
        try:
            child = self.tickers.lookup(ticker) if ticker else None
        except Exception as e:  # any reason: the child stays a fund; the parent is looked through
            res.warnings.append(f"{r['name']}: could not be looked up ({type(e).__name__}); "
                                "kept as a fund")  # fmt: skip
            return stay
        if child is None:
            res.warnings.append(f"{r['name']}: no SEC series; kept as a fund")
            return stay
        if child.series_id in path:
            res.warnings.append(f"{r['name']}: loop through {child.series_id}")
            return stay
        try:
            return self._expand(
                child.series_id, child.cik, as_of, w * scale, depth + 1,
                (*path, child.series_id), res,
            )  # fmt: skip
        except FilingNotFound:
            res.warnings.append(f"{r['name']}: no filing for {child.series_id}; kept as a fund")
            return stay
        except Exception as e:  # no network, a status, a bad filing: the same, for any reason
            res.warnings.append(
                f"{r['name']}: could not be looked up ({type(e).__name__}); kept as a fund"
            )
            return stay

    # --- merging -----------------------------------------------------------------------
    @staticmethod
    def _merge(leaves: list[Leaf]) -> list[Leaf]:
        out: dict[tuple, Leaf] = {}
        for lf in leaves:
            if lf.kind == "stock":
                key = (lf.kind, lf.security_id, lf.data_as_of)
            elif lf.kind == "tail":
                key = (lf.kind, lf.series_id, lf.country or UNKNOWN, lf.data_as_of)
            elif lf.kind == "bond":
                key = (lf.kind, lf.bond_type, lf.maturity_bucket, lf.region, lf.data_as_of)
            elif lf.kind in ("cash", "other"):
                key = (lf.kind, lf.series_id, lf.data_as_of)
            else:
                key = (lf.kind, lf.series_id, lf.name, lf.data_as_of)
            cur = out.get(key)
            out[key] = lf if cur is None else _add(cur, lf)
        return list(out.values())


def _add(a: Leaf, b: Leaf) -> Leaf:
    return Leaf(
        a.kind, a.weight + b.weight, a.data_as_of, a.series_id, a.name, a.security_id, a.country,
        a.bond_type, a.maturity_bucket, a.region, a.count + b.count,
    )  # fmt: skip


def _scaled(a: Leaf, k: float) -> Leaf:
    return Leaf(
        a.kind, a.weight * k, a.data_as_of, a.series_id, a.name, a.security_id, a.country,
        a.bond_type, a.maturity_bucket, a.region, a.count,
    )  # fmt: skip
