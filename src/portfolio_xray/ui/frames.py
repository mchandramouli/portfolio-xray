"""Data-frame shaping for the page: drill-down, top names, overlap, method shares, money and
percent formatting. Pure functions of data the engine returned; no database, no engine code.
"""

from __future__ import annotations

import pandas as pd

LEVELS = [
    "asset_class", "region", "cap", "style", "sector", "underlying_name", "source_holding",
]  # fmt: skip
LEVEL_LABELS = {
    "asset_class": "Asset class", "region": "Region", "cap": "Size", "style": "Style",
    "sector": "Sector", "underlying_name": "Holding", "source_holding": "Source holding",
}  # fmt: skip  # the plain name of each level: caption and table column alike
UNKNOWN = "Unknown"
METHODS = (
    "manual", "proxy", "lookthrough", "fund_level", "reference", "heuristic", "unclassified",
)  # fmt: skip
STOCK_CLASSES = ("US Equity", "Intl Equity")


def apply_path(df: pd.DataFrame, path: list[str]) -> pd.DataFrame:
    for level, value in zip(LEVELS, path, strict=False):
        df = df[df[level] == value]
    return df


def level_children(df: pd.DataFrame, path: list[str], level: str | None = None) -> pd.DataFrame:
    """Groups one level below `path`, in cents, largest first. Negative rows sort last."""
    level = level or LEVELS[len(path)]
    sub = apply_path(df, path)
    if sub.empty:
        return pd.DataFrame(columns=[level, "value_cents"])
    return (
        sub.groupby(level, as_index=False)["value_cents"]
        .sum()
        .sort_values(["value_cents", level], ascending=[False, True], ignore_index=True)
    )


def effective_path(df: pd.DataFrame, path: list[str]) -> list[str]:
    """Skip every level whose rows all share one value, whatever the value, so a drill does not
    step through a one-row table ("US" under US Equity, "Unknown" under bonds). The path stays a
    list of real values and the rows under it are the same rows: nothing is added or dropped.
    A path can skip several levels in a row. The asset-class level (the root) is never skipped:
    a filter that leaves one class still opens on a one-row table of it."""
    path = list(path)
    while path and len(path) < len(LEVELS) - 1:
        kids = level_children(df, path)
        if len(kids) == 1:
            path.append(kids.iloc[0, 0])
        else:
            break
    return path


def drill_down(df: pd.DataFrame, path: list[str], value: str) -> list[str]:
    if len(path) >= len(LEVELS) - 1:
        return list(path)
    return effective_path(df, [*path, value])


def drill_up(path: list[str], index: int) -> list[str]:
    """Breadcrumb click: index 0 is the root; index i keeps the first i values."""
    return list(path[: max(0, min(index, len(path)))])


def chosen_steps(df: pd.DataFrame, path: list[str]) -> list[int]:
    """The 1-based positions in `path` the user chose. A step is skipped, and so not shown in
    the breadcrumb, when its level had one value to pick (the table had one row). Step 1, the
    asset class, is always chosen: its table is always shown."""
    keep = []
    for i in range(1, len(path) + 1):
        if i == 1 or len(level_children(df, path[: i - 1])) > 1:
            keep.append(i)
    return keep


def breadcrumb(df: pd.DataFrame, path: list[str]) -> list[tuple[str, int]]:
    """(label, keep) pairs for `All > US Equity > Large`. Clicking a part keeps the path up to and
    including it. A skipped level is not shown; the last part is the current one."""
    crumbs = [("All", 0)]
    for i in chosen_steps(df, path):
        crumbs.append((path[i - 1], i))
    return crumbs


def next_level(df: pd.DataFrame, path: list[str]) -> str | None:
    path = effective_path(df, path)
    return LEVELS[len(path)] if len(path) < len(LEVELS) else None


COLUMN_NAMES = LEVEL_LABELS  # one set of names, so the caption and the columns agree


def drill_table(kids: pd.DataFrame, level: str, here: int) -> pd.DataFrame:
    """The table beside the chart: the level's plain name, "Value" and "Share" of this level."""
    return pd.DataFrame(
        {
            COLUMN_NAMES.get(level, level): kids[level].to_numpy(),
            "Value": kids["value_cents"].map(fmt_money).to_numpy(),
            "Share": kids["value_cents"].map(lambda v: pct(int(v), here)).to_numpy(),
        }
    )


CHART_CONFIG = {"staticPlot": True}  # a picture: no click, zoom or hover changes anything


def level_chart(plot: pd.DataFrame, level: str):
    """The treemap of one level. No root tile, so nothing reads "here"."""
    import plotly.express as px

    named = plot.rename(columns={level: COLUMN_NAMES.get(level, level)})
    fig = px.treemap(named, path=[COLUMN_NAMES.get(level, level)], values="value_cents")
    fig.update_traces(textinfo="label+percent root", hoverinfo="skip", hovertemplate=None)
    fig.update_layout(margin={"t": 10, "l": 0, "r": 0, "b": 0})
    return fig


def contributors(sub: pd.DataFrame, n: int = 25) -> tuple[pd.DataFrame, int, int]:
    """(the top `n` contributors with a Share column, how many there are in all, the cents in
    the rows not shown). Share is the row's percent of this level's total. The shown rows plus
    the not-shown cents are the level total."""
    g = (
        sub.groupby(["underlying_name", "source_holding", "method"], as_index=False)["value_cents"]
        .sum()
        .sort_values(["value_cents", "underlying_name"], ascending=[False, True], ignore_index=True)
    )
    here = int(g["value_cents"].sum())
    top = g.head(n).copy()
    top["Share"] = top["value_cents"].map(lambda v: pct(int(v), here))
    return top, len(g), here - int(top["value_cents"].sum())


def contributors_title(count: int, n: int = 25) -> str:
    return f"Top {n} of {count:,} contributors" if count > n else "Contributors"


def name_totals(df: pd.DataFrame, n: int = 25) -> dict[str, int]:
    """The three parts of the portfolio total on the Top names tab, in cents: the top `n` single
    names, the other single names, and everything that is not a single name (funds not looked
    through, bond groups, cash, long-tail names). They sum to the total of `df` to the cent."""
    total = int(df["value_cents"].sum())
    named = single_names(df)
    singles = int(named["value_cents"].sum()) if len(named) else 0
    top = int(top_names(df, n)["value_cents"].sum()) if len(named) else 0
    return {"top": top, "other_singles": singles - top, "not_single": total - singles,
            "total": total}  # fmt: skip


def name_count(df: pd.DataFrame) -> int:
    """How many distinct single names there are (the N in "Top 25 of N names")."""
    named = single_names(df)
    return int(named["security_id"].nunique()) if len(named) else 0


def single_names(df: pd.DataFrame) -> pd.DataFrame:
    """The rows `top_names` counts as single stocks."""
    return df[
        df["security_id"].notna()
        & df["asset_class"].isin(STOCK_CLASSES)
        & ~df["method"].isin(["fund_level", "unclassified"])
    ]


NO_SECTOR = "No sector"


def stock_rows(df: pd.DataFrame) -> pd.DataFrame:
    """The rows in the stock asset classes. Unclassified is its own class, so it is not here
    until a classification gives it a stock part."""
    return df[df["asset_class"].isin(STOCK_CLASSES)]


def stock_dollars(df: pd.DataFrame) -> int:
    return int(stock_rows(df)["value_cents"].sum())


def sector_totals(df: pd.DataFrame) -> pd.DataFrame:
    """Stock dollars by sector: columns `sector`, `value_cents`. Named sectors largest first,
    then "No sector" (rows whose sector is Unknown) always last, left out when zero. The rows
    add up to `stock_dollars(df)` to the cent."""
    stocks = stock_rows(df)
    if stocks.empty:
        return pd.DataFrame({"sector": [], "value_cents": []})
    unknown = stocks["sector"].isna() | (stocks["sector"] == UNKNOWN)
    named = (
        stocks[~unknown].groupby("sector", as_index=False)["value_cents"].sum()
        .sort_values(["value_cents", "sector"], ascending=[False, True], ignore_index=True)
    )  # fmt: skip
    none = int(stocks[unknown]["value_cents"].sum())
    if none:
        named = pd.concat(
            [named, pd.DataFrame({"sector": [NO_SECTOR], "value_cents": [none]})],
            ignore_index=True,
        )
    return named


def sector_label(cents: int, whole: int) -> str:
    return f"{fmt_money(cents)} ({pct(cents, whole)})"


def sector_table(df: pd.DataFrame) -> pd.DataFrame:
    """Sector, Value, Share (of the stock dollars) in bar order, and a Total row. Empty when
    there are no stocks."""
    t = sector_totals(df)
    if t.empty:
        return pd.DataFrame(columns=["Sector", "Value", "Share"])
    whole = int(t["value_cents"].sum())
    body = pd.DataFrame(
        {
            "Sector": t["sector"].to_numpy(),
            "Value": t["value_cents"].map(lambda v: fmt_money(int(v))).to_numpy(),
            "Share": t["value_cents"].map(lambda v: pct(int(v), whole)).to_numpy(),
        }
    )
    total = pd.DataFrame(
        [{"Sector": "Total", "Value": fmt_money(whole), "Share": pct(whole, whole)}]
    )
    return pd.concat([body, total], ignore_index=True)


def sector_chart(t: pd.DataFrame):
    """One horizontal bar per sector, first row on top, each labelled with dollars and percent
    of the stock dollars. A picture: draw it with `CHART_CONFIG`."""
    import plotly.graph_objects as go

    whole = int(t["value_cents"].sum())
    fig = go.Figure(
        go.Bar(
            x=(t["value_cents"] / 100).tolist(), y=t["sector"].tolist(), orientation="h",
            text=[sector_label(int(v), whole) for v in t["value_cents"]],
            textposition="outside", hoverinfo="skip", cliponaxis=False,
        )
    )  # fmt: skip
    fig.update_layout(
        yaxis={"autorange": "reversed"},
        xaxis={"visible": False, "fixedrange": True},
        margin={"t": 10, "l": 0, "r": 120, "b": 0},
        height=max(200, 34 * len(t) + 40),
    )
    fig.update_yaxes(fixedrange=True)
    return fig


def fmt_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def pct(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "0.0%"


def method_share(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("method", as_index=False)["value_cents"].sum()
    total = int(g["value_cents"].sum())
    g["share"] = g["value_cents"].map(lambda v: pct(int(v), total))
    order = {m: i for i, m in enumerate(METHODS)}
    return g.sort_values("method", key=lambda s: s.map(order)).reset_index(drop=True)


METHOD_EXPLANATIONS = {
    "manual": "You entered the classification yourself (an entry on the Classify tab, or in the "
    "overrides file).",
    "proxy": "You named a public fund that stands in for the holding, and its mix is used.",
    "lookthrough": "A fund was opened up from its public filing, so each stock or bond inside "
    "it is counted on its own.",
    "fund_level": "A fund was classified as a whole from its category. Used when its filing "
    "was not available or it is kept whole (cash and alternatives funds), and for the small "
    "names left over when a fund was looked through.",
    "reference": "A directly held stock, placed in region, size and style by the index funds "
    "the app uses as a reference.",
    "heuristic": "Worked out from the holding's own description or the data provider's "
    "details: bonds and CDs read from their names, cash and money-market funds, stocks "
    "without a reference match.",
    "unclassified": "Nothing above could identify the holding. It is kept at its full value "
    "so your totals still match your statements.",
}  # one plain sentence per classification method, in the order METHODS gives


def method_table(df: pd.DataFrame) -> pd.DataFrame:
    """Dollars by method with an explanation of each and a Total row equal to the total of `df`.
    Methods are in `METHODS` order; one that does not occur is not listed."""
    m = method_share(df)
    total = int(df["value_cents"].sum())
    out = pd.DataFrame(
        {
            "Method": m["method"].to_numpy(),
            "What it means": m["method"].map(METHOD_EXPLANATIONS).fillna("").to_numpy(),
            "Value": m["value_cents"].map(fmt_money).to_numpy(),
            "Share": m["share"].to_numpy(),
        }
    )
    return pd.concat(
        [out, pd.DataFrame([{"Method": "Total", "What it means": "", "Value": fmt_money(total),
                             "Share": pct(total, total)}])],
        ignore_index=True,
    )  # fmt: skip


def estimate_share(df: pd.DataFrame) -> tuple[int, int]:
    """(dollars from override entries marked estimate, dollars in total), in cents."""
    return int(df.loc[df["estimate"] == 1, "value_cents"].sum()), int(df["value_cents"].sum())


def market_type_coverage(df: pd.DataFrame) -> tuple[int, int]:
    """(look-through stock dollars with a market-type value, all look-through stock dollars).
    US rows carry "US", so only real gaps count as Unknown."""
    stocks = df[(df["method"] == "lookthrough") & df["asset_class"].isin(STOCK_CLASSES)]
    known = stocks[stocks["market_type"] != UNKNOWN]
    return int(known["value_cents"].sum()), int(stocks["value_cents"].sum())


def top_names(df: pd.DataFrame, n: int = 25) -> pd.DataFrame:
    """Largest underlying securities across all funds and direct holdings.

    Rows with a security ID are grouped by it, so the same company held directly and through
    three funds is one line. Single stocks only: funds, trusts, private funds, look-through
    tails, bond groups, cash and Other are left out.
    """
    named = single_names(df)
    if named.empty:
        return pd.DataFrame(columns=["name", "value_cents", "share", "held_through", "funds"])
    total = int(df["value_cents"].sum())
    g = (
        named.groupby("security_id")
        .agg(
            name=("underlying_name", "first"),
            value_cents=("value_cents", "sum"),
            funds=("source_holding", lambda s: sorted(set(s))),
        )
        .reset_index()
    )
    g["held_through"] = g["funds"].map(len)
    g["funds"] = g["funds"].map(", ".join)
    g["share"] = g["value_cents"].map(lambda v: pct(int(v), total))
    return (
        g.sort_values("value_cents", ascending=False)
        .head(n)
        .reset_index(drop=True)[["name", "value_cents", "share", "held_through", "funds"]]
    )


def overlap_matrix(df: pd.DataFrame, min_value_cents: int = 0) -> pd.DataFrame:
    """Overlap between funds: the share of the smaller fund's look-through dollars that sit in
    securities the other also holds. Symmetric in the pair; the diagonal is 100.

    Funds with no named underlying securities (fund-level rows only) do not appear.
    """
    named = df[df["security_id"].notna() & (df["method"].isin(["lookthrough", "proxy"]))]
    named = named[named["asset_class"].isin(["US Equity", "Intl Equity"])]
    by_fund = named.groupby(["source_holding", "security_id"])["value_cents"].sum().reset_index()
    totals = by_fund.groupby("source_holding")["value_cents"].sum()
    funds = [f for f in totals.sort_values(ascending=False).index if totals[f] > min_value_cents]
    weights = {
        f: (g.set_index("security_id")["value_cents"] / totals[f]).to_dict()
        for f, g in by_fund.groupby("source_holding")
        if f in funds
    }
    m = pd.DataFrame(index=funds, columns=funds, dtype=float)
    for a in funds:
        for b in funds:
            wa, wb = weights[a], weights[b]
            m.loc[a, b] = 100.0 * sum(min(wa[k], wb[k]) for k in wa.keys() & wb.keys())
    return m


def lookthrough_table(cov: pd.DataFrame) -> pd.DataFrame:
    """Display columns and the 10% flag for `lookthrough_coverage`."""
    out = cov.copy()
    tot = out["value_cents"].where(out["value_cents"] != 0, 1)
    out["tail_share"] = (100.0 * out["tail_cents"] / tot).round(1)
    out["other_share"] = (100.0 * out["other_cents"] / tot).round(1)
    out["flag"] = out["other_share"].abs().gt(10.0).map({True: "OTHER OVER 10%", False: ""})
    out["filings"] = out.apply(
        lambda r: r["oldest"] if r["oldest"] == r["newest"] else f"{r['oldest']} to {r['newest']}",
        axis=1,
    )
    return out[["fund", "filings", "tail_share", "other_share", "flag"]]


def dollars_by_filing_date(df: pd.DataFrame) -> pd.DataFrame:
    """Look-through dollars by the date of the filing they came from."""
    lt = df[df["method"].isin(["lookthrough", "proxy"])]
    g = lt.groupby("data_as_of", as_index=False)["value_cents"].sum()
    return g.sort_values("data_as_of").reset_index(drop=True)


def share_by_method_group(df: pd.DataFrame) -> dict[str, float]:
    """Percent of dollars that are `lookthrough`, `proxy` or `manual` (the Phase 2 target)."""
    total = int(df["value_cents"].sum())
    if not total:
        return {"resolved": 0.0, "unclassified": 0.0}
    resolved = int(df[df["method"].isin(["lookthrough", "proxy", "manual"])]["value_cents"].sum())
    unc = int(df[df["method"] == "unclassified"]["value_cents"].sum())
    return {"resolved": 100.0 * resolved / total, "unclassified": 100.0 * unc / total}


def clean_text(v) -> str:
    """A missing text value (None, or the NaN pandas makes of it) is the empty string."""
    return "" if v is None or v != v else str(v).strip()


def held_frame(rows: list[dict]) -> pd.DataFrame:
    """The engine's `/unclassified` answer with `symbol` and `cusip` as plain text, empty when
    missing, plus the display `value`. Pandas turns a column of text and None into NaN, which
    reads "nan" on the page and cannot be sent back as JSON."""
    held = pd.DataFrame(rows)
    for col in ("symbol", "cusip", "description", "reason"):
        held[col] = held[col].map(clean_text).astype(object)
    held["value"] = held["value_cents"].map(lambda v: fmt_money(int(v)))
    return held


def holding_label(row: dict) -> str:
    """One line for the Holding dropdown: symbol or CUSIP (the description's own words when
    there is neither), description, value."""
    ident = clean_text(row.get("symbol")) or clean_text(row.get("cusip"))
    parts = [ident, clean_text(row.get("description")), fmt_money(int(row["value_cents"]))]
    return " | ".join(p for p in parts if p)


def classify_body(row: dict, proxy: str, rows: list[dict] | None, status: str) -> dict:
    """The body for POST /classify. The engine matches a holding by symbol, else CUSIP, else
    description; the description is sent only when the holding has neither."""
    symbol, cusip = clean_text(row.get("symbol")), clean_text(row.get("cusip"))
    return {
        "symbol": symbol or None,
        "cusip": None if symbol else (cusip or None),
        "description": clean_text(row.get("description")) if not (symbol or cusip) else None,
        "proxy": proxy or None, "rows": rows or None, "status": status,
    }  # fmt: skip


def exposures_frame(payload: dict) -> pd.DataFrame:
    """The engine's `/exposures` answer (`{columns, rows}`) as a data frame."""
    return pd.DataFrame(payload["rows"], columns=payload["columns"])
