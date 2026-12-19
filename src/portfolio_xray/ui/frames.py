"""Data-frame shaping for the page: drill-down, top names, overlap, method shares, money and
percent formatting. Pure functions of data the engine returned; no database, no engine code.
"""

from __future__ import annotations

import pandas as pd

LEVELS = [
    "asset_class", "region", "cap", "style", "sector", "holding", "source_holding",
]  # fmt: skip
LEVEL_LABELS = {
    "asset_class": "Asset class", "region": "Region", "cap": "Size", "style": "Style",
    "sector": "Sector", "holding": "Holding", "source_holding": "Source holding",
}  # fmt: skip  # the plain name of each level: caption and table column alike
UNKNOWN = "Unknown"
METHODS = (
    "manual", "proxy", "lookthrough", "fund_level", "reference", "heuristic", "unclassified",
)  # fmt: skip
STOCK_CLASSES = ("US Equity", "Intl Equity")
ASSET_CLASSES = (
    "US Equity", "Intl Equity", "US Bonds", "Intl Bonds", "Cash", "Alternatives",
    "Private Equity", "Other",
)  # fmt: skip  # the one place the page names the asset classes
PRIVATE_EQUITY = "Private Equity"


# --- one row per company (task 3.39) ---------------------------------------------------------
# Each fund filing spells a company's name its own way, so grouping by name splits one company
# into several rows. A holding is one security identifier; rows with no identifier (fund tails
# such as "Other (31 names)") keep their name. Identifiers are never merged by name: the group
# key is the identifier, and the shown name is only a label for it.
def holding_key(security_id, name) -> str:
    """The group key of one exposure row: `id:<security_id>`, else `name:<its name>`. A key from
    an identifier can never equal a key from a name, and two identifiers never share a key."""
    sid = clean_text(security_id)
    return f"id:{sid}" if sid else f"name:{clean_text(name)}"


def with_holding(df: pd.DataFrame) -> pd.DataFrame:
    """`df` with two columns added: `holding` (the group key) and `holding_name` (the name
    shown). The shown name of an identifier is the spelling with the most dollars among the rows
    of `df` (ties: first by alphabet), so call it once per view on the filtered rows. A frame
    that already has them is returned as it is."""
    if "holding" in df.columns:
        return df
    out = df.copy()
    ids = out["security_id"] if "security_id" in out.columns else pd.Series(None, index=out.index)
    out["holding"] = [holding_key(i, n) for i, n in zip(ids, out["underlying_name"], strict=True)]
    names = out["underlying_name"].map(clean_text)
    spelled = (
        pd.DataFrame({"holding": out["holding"], "name": names, "v": out["value_cents"]})
        .groupby(["holding", "name"], as_index=False)["v"].sum()
        .sort_values(["holding", "v", "name"], ascending=[True, False, True])
        .drop_duplicates("holding")
    )  # fmt: skip
    shown = dict(zip(spelled["holding"], spelled["name"], strict=True))
    out["holding_name"] = out["holding"].map(shown)
    return out


def holding_names(df: pd.DataFrame) -> dict[str, str]:
    """The shown name of each holding key in `df`."""
    d = with_holding(df)
    return dict(zip(d["holding"], d["holding_name"], strict=True))


def apply_path(df: pd.DataFrame, path: list[str]) -> pd.DataFrame:
    df = with_holding(df)
    for level, value in zip(LEVELS, path, strict=False):
        df = df[df[level] == value]
    return df


def level_children(df: pd.DataFrame, path: list[str], level: str | None = None) -> pd.DataFrame:
    """Groups one level below `path`, in cents, largest first. Negative rows sort last."""
    level = level or LEVELS[len(path)]
    df = with_holding(df)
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


def path_label(df: pd.DataFrame, level: str, value: str) -> str:
    """The text for one path value: a holding shows its name, not its key."""
    return holding_names(df).get(value, value) if level == "holding" else value


def breadcrumb(df: pd.DataFrame, path: list[str]) -> list[tuple[str, int]]:
    """(label, keep) pairs for `All > US Equity > Large`. Clicking a part keeps the path up to and
    including it. A skipped level is not shown; the last part is the current one."""
    crumbs = [("All", 0)]
    for i in chosen_steps(df, path):
        crumbs.append((path_label(df, LEVELS[i - 1], path[i - 1]), i))
    return crumbs


def next_level(df: pd.DataFrame, path: list[str]) -> str | None:
    path = effective_path(df, path)
    return LEVELS[len(path)] if len(path) < len(LEVELS) else None


COLUMN_NAMES = LEVEL_LABELS  # one set of names, so the caption and the columns agree


# --- sorting (task 3.36b) --------------------------------------------------------------------
# The three clickable tables are sorted here, not by the browser: in cell-selection mode a click
# on the browser's own header also reports a row. A column spec maps each
# shown header to (source column, "text" | "number"). Sorting is on the source values, never on
# the formatted text, so $9.00 sorts before $10.00.
ARROWS = {True: " ▲", False: " ▼"}


def sort_frame(
    df: pd.DataFrame,
    columns: dict[str, tuple[str, str]],
    sort: tuple[str, bool] | None,
    pin_last: tuple[str, list[str]] | None = None,
) -> pd.DataFrame:
    """`df` ordered by `sort` = (shown header, ascending). Text sorts without regard to case;
    ties break by the first text column, A to Z, whatever the direction. The original index is
    kept (a row keeps its position in the source), no row is added or dropped. Rows of
    `pin_last` = (column, values) stay at the end, in the order they came. None, or a header
    that is not a column, leaves the frame as it is."""
    if not sort or sort[0] not in columns:
        return df
    header, ascending = sort
    tie = next((src for src, kind in columns.values() if kind == "text"), None)
    keyed = pd.DataFrame(index=df.index)
    src, kind = columns[header]
    keyed["k"] = df[src].astype(str).str.lower() if kind == "text" else df[src].astype(int)
    by, asc = ["k"], [ascending]
    if tie is not None:
        keyed["t"] = df[tie].astype(str).str.lower()
        by.append("t")
        asc.append(True)
    keyed["pos"] = range(len(df))  # a full tie keeps the order it came in
    by.append("pos")
    asc.append(True)
    out = df.loc[keyed.sort_values(by, ascending=asc, kind="stable").index]
    if pin_last:
        col, values = pin_last
        pinned = out[col].isin(values)
        out = pd.concat([out[~pinned], out[pinned]])
    return out


def click_sort(
    current: tuple[str, bool] | None, header: str, columns: dict[str, tuple[str, str]]
) -> tuple[str, bool]:
    """The sort after a click on `header`: the same header again reverses; a new one starts A to Z
    for a name and largest first for a number."""
    if current and current[0] == header:
        return header, not current[1]
    return header, columns[header][1] == "text"


def header_labels(
    columns: dict[str, tuple[str, str]], sort: tuple[str, bool] | None
) -> dict[str, str]:
    """The header text to draw for each column: an arrow on the sorted one only."""
    return {h: h + (ARROWS[sort[1]] if sort and sort[0] == h else "") for h in columns}


def header_column(shown: str, columns: dict[str, tuple[str, str]]) -> str | None:
    """The column a shown header names, arrow or not; None when it is not one of them."""
    for arrow in ARROWS.values():
        if shown.endswith(arrow):
            shown = shown[: -len(arrow)]
    return shown if shown in columns else None


def drill_columns(level: str) -> dict[str, tuple[str, str]]:
    return {
        COLUMN_NAMES.get(level, level): (level, "text"),
        "Value": ("value_cents", "number"),
        "Share": ("value_cents", "number"),
    }


SECTOR_COLUMNS = {
    "Sector": ("sector", "text"), "Share": ("value_cents", "number"),
}  # fmt: skip
CLASSIFY_COLUMNS = {
    "symbol": ("symbol", "text"), "cusip": ("cusip", "text"),
    "description": ("description", "text"), "value": ("value_cents", "number"),
    "reason": ("reason", "text"),
}  # fmt: skip


SAVED_COLUMNS = {
    "Holding": ("holding", "text"), "Classified as": ("how", "text"),
    "Status": ("status", "text"), "Value": ("value_cents", "number"),
}  # fmt: skip


def saved_frame(entries: list[dict]) -> pd.DataFrame:
    """The engine's `/classifications` answer as a frame: the holding it applies to (its
    description, or the key's own value and "not held" when nothing held matches), what it is
    classified as (a proxy ticker or the asset classes of its rows), status and value."""
    rows = []
    for e in entries:
        how = (
            f"as {e['proxy']}"
            if e["proxy"]
            else "rows: " + ", ".join(r.get("asset_class", "?") for r in e["rows"])
        )
        held = e["description"] is not None
        rows.append(
            {
                "holding": clean_text(e["description"]) if held else f"{e['value']} (not held)",
                "how": how, "status": e["status"], "value_cents": int(e["value_cents"]),
                "key": e["key"], "value": e["value"], "proxy": e["proxy"], "rows": e["rows"],
            }
        )  # fmt: skip
    return pd.DataFrame(
        rows,
        columns=["holding", "how", "status", "value_cents", "key", "value", "proxy", "rows"],
    )


def saved_table(ordered: pd.DataFrame) -> pd.DataFrame:
    """The columns drawn: Holding, Classified as, Status, Value."""
    return pd.DataFrame(
        {
            "Holding": ordered["holding"].to_numpy(), "Classified as": ordered["how"].to_numpy(),
            "Status": ordered["status"].to_numpy(),
            "Value": ordered["value_cents"].map(fmt_money).to_numpy(),
        }
    )  # fmt: skip


def applied_filter(saved: dict, accounts: dict[str, str], types, institutions) -> dict:
    """What choosing a saved filter selects now: its accounts that are still open and current
    (`accounts` maps account key to label), its account types and institutions that still
    exist. Anything closed or gone is left out, with no message."""
    return {
        "accounts": [a for a in saved["accounts"] if a in accounts],
        "account_types": [t for t in saved["account_types"] if t in set(types)],
        "institutions": [i for i in saved["institutions"] if i in set(institutions)],
    }


# --- the links at the end of a line (task 4.6b) ------------------------------------------------
# "Change" and "Set" are tertiary buttons drawn as links: the theme's link colour and an underline.
# Streamlit 1.67.0 publishes no link-colour variable, so the two values of a real markdown link are
# written out. One rule, here; the keys it names are the buttons' keys.
LINK_KEYS = ("incl_change", "proj_c_start", "proj_c_mix", "proj_c_people", "proj_c_savings",
             "proj_c_w", "proj_c_plan", "proj_c_stress")  # fmt: skip
LINK_LIGHT, LINK_DARK = "rgb(36, 79, 180)", "rgb(133, 184, 248)"
_SELECT = ", ".join(f".st-key-{k} button" for k in LINK_KEYS)
_TEXT = ", ".join(f".st-key-{k} button p" for k in LINK_KEYS)
LINK_CSS = (
    f"<style>{_SELECT} {{ padding: 0; min-height: 0; }}\n"
    f"{_TEXT} {{ color: {LINK_LIGHT}; text-decoration: underline;"
    " text-underline-offset: 3px; }\n"
    f"@media (prefers-color-scheme: dark) {{ {_TEXT} {{ color: {LINK_DARK}; }} }}\n"
    ".st-key-incl_line [data-testid=stMarkdownContainer] { margin-bottom: 0; }\n"
    ".st-key-incl_line p { font-size: 1.25rem; margin: 0; }</style>"
)


# --- the "Included:" line above Portfolio's tabs (task 4.5) -----------------------------------
EMPTY_SELECTION = {"accounts": [], "account_types": [], "institutions": []}


def copy_selection(sel: dict) -> dict:
    return {k: list(v) for k, v in sel.items()}


NOTHING_MATCHES = "Nothing matches these filters."
_MD_SPECIAL = "\\`*_{}[]<>#|~$"


def md_text(text: str) -> str:
    """A name shown inside markdown as typed: its markdown marks and dollar signs escaped."""
    return "".join("\\" + c if c in _MD_SPECIAL else c for c in text)


def selection_is_empty(sel: dict) -> bool:
    return not any(sel[k] for k in EMPTY_SELECTION)


def selection_counts(sel: dict) -> str:
    """ "2 accounts, 1 institution": the counts of what is selected, singular and plural right."""
    parts = []
    for key, one, many in (
        ("accounts", "account", "accounts"),
        ("account_types", "account type", "account types"),
        ("institutions", "institution", "institutions"),
    ):
        n = len(sel[key])
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    return ", ".join(parts)


def matching_accounts(options: list[dict], sel: dict) -> int:
    """How many of the engine's accounts (`GET /filters`) the selection leaves: any of the chosen
    values within a box, all three boxes together, as the engine's own filter."""
    boxes = (("account_key", "accounts"), ("account_type", "account_types"),
             ("institution", "institutions"))  # fmt: skip
    return sum(all(not sel[k] or o[col] in sel[k] for col, k in boxes) for o in options)


def applied_name(sel: dict, saved: list[dict], options: list[dict]) -> str | None:
    """The saved filter whose selection now is exactly `sel`, or None. A saved filter with a
    closed account is compared without it."""
    labels = {o["account_key"]: o["label"] for o in options}
    types = sorted({o["account_type"] for o in options})
    insts = sorted({o["institution"] for o in options})
    for f in saved:
        now = applied_filter(f, labels, types, insts)
        if all(set(now[k]) == set(sel[k]) for k in EMPTY_SELECTION):
            return f["name"]
    return None


def included_line(sel: dict, saved: list[dict], options: list[dict], total_cents: int) -> str:
    """ "Included: *what* · N of M accounts · $total" (markdown). *What* is "All accounts" for no
    selection, a saved filter's name when the selection is exactly that filter's, else the
    counts of what is selected."""
    if selection_is_empty(sel):
        what = "All accounts"
    else:
        name = applied_name(sel, saved, options)
        what = md_text(name) if name is not None else selection_counts(sel)
    n, m = matching_accounts(options, sel), len(options)
    return f"**Included:** {what} · {n} of {m} accounts · **{md_text(fmt_money(total_cents))}**"


def level_labels(kids: pd.DataFrame, level: str, names: dict[str, str] | None) -> list[str]:
    """The text shown for each row's group: the holding level shows names, not keys."""
    if level == "holding" and names is not None:
        return [names[k] for k in kids[level]]
    return list(kids[level])


def drill_table(
    kids: pd.DataFrame, level: str, here: int, names: dict[str, str] | None = None
) -> pd.DataFrame:
    """The table beside the chart: the level's plain name, "Value" and "Share" of this level."""
    return pd.DataFrame(
        {
            COLUMN_NAMES.get(level, level): level_labels(kids, level, names),
            "Value": kids["value_cents"].map(fmt_money).to_numpy(),
            "Share": kids["value_cents"].map(lambda v: pct(int(v), here)).to_numpy(),
        }
    )


CHART_CONFIG = {"staticPlot": True}  # a picture: no click, zoom or hover changes anything


def chart_labels(plot: pd.DataFrame, level: str, names: dict[str, str] | None) -> list[str]:
    """The tile labels. A treemap adds tiles with one label together, so two holdings that
    share a shown name get their key after it: the picture then has a tile for each."""
    labels = level_labels(plot, level, names)
    if level != "holding":
        return labels
    dup = {x for x in labels if labels.count(x) > 1}
    return [f"{x} ({k.removeprefix('id:')})" if x in dup else x
            for x, k in zip(labels, plot[level], strict=True)]  # fmt: skip


def level_chart(plot: pd.DataFrame, level: str, names: dict[str, str] | None = None):
    """The treemap of one level. No root tile, so nothing reads "here"."""
    import plotly.express as px

    plot = plot.assign(**{level: chart_labels(plot, level, names)})
    named = plot.rename(columns={level: COLUMN_NAMES.get(level, level)})
    fig = px.treemap(named, path=[COLUMN_NAMES.get(level, level)], values="value_cents")
    fig.update_traces(textinfo="label+percent root", hoverinfo="skip", hovertemplate=None)
    fig.update_layout(margin={"t": 10, "l": 0, "r": 0, "b": 0})
    return fig


def contributors(sub: pd.DataFrame, n: int = 25) -> tuple[pd.DataFrame, int, int]:
    """(the top `n` contributors with a Share column, how many there are in all, the cents in
    the rows not shown). One row per holding: `holding_name`, `held_through` (the source holding
    when there is one, else "N holdings"), `methods` (the distinct methods in `METHODS` order,
    comma separated), `value_cents`. Share is the row's percent of this level's total. The shown
    rows plus the not-shown cents are the level total."""
    sub = with_holding(sub)
    order = {m: i for i, m in enumerate(METHODS)}

    def methods(s: pd.Series) -> str:
        return ", ".join(sorted(set(s), key=lambda m: (order.get(m, len(order)), m)))

    def through(s: pd.Series) -> str:
        funds = sorted(set(s))
        return funds[0] if len(funds) == 1 else f"{len(funds):,} holdings"

    g = (
        sub.groupby("holding", as_index=False)
        .agg(
            holding_name=("holding_name", "first"),
            held_through=("source_holding", through),
            methods=("method", methods),
            value_cents=("value_cents", "sum"),
        )
        .sort_values(["value_cents", "holding_name", "holding"], ascending=[False, True, True],
                     ignore_index=True)
    )  # fmt: skip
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


def sector_holdings(df: pd.DataFrame, sector: str, n: int = 25) -> tuple[pd.DataFrame, int, int]:
    """(the top `n` holdings in one sector bar, how many there are, the cents in the rows not
    shown). One row per underlying name; `Share` is of the sector's dollars. `sector` may be
    "No sector". The shown rows plus the not-shown cents equal the sector's bar to the cent."""
    stocks = stock_rows(with_holding(df))
    unknown = stocks["sector"].isna() | (stocks["sector"] == UNKNOWN)
    rows = (
        stocks[unknown] if sector == NO_SECTOR else stocks[~unknown & (stocks["sector"] == sector)]
    )
    g = (
        rows.groupby("holding", as_index=False)
        .agg(holding_name=("holding_name", "first"), value_cents=("value_cents", "sum"))
        .sort_values(["value_cents", "holding_name", "holding"], ascending=[False, True, True],
                     ignore_index=True)
    )  # fmt: skip
    whole = int(g["value_cents"].sum())
    top = g.head(n).copy()
    top["Share"] = top["value_cents"].map(lambda v: pct(int(v), whole))
    return top, len(g), whole - int(top["value_cents"].sum())


def imported_on(stamp: str, tz_name: str | None) -> str:
    """The date a statement was read, in the user's timezone, from the engine's UTC timestamp
    (`2026-12-06T01:21:47+00:00`). With no timezone, or one that does not resolve, the UTC date
    followed by "(UTC)". Only this date is converted: a statement's own date is not."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    moment = datetime.fromisoformat(stamp)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    utc = moment.astimezone(UTC)
    if tz_name:
        try:
            return str(utc.astimezone(ZoneInfo(tz_name)).date())
        except (ZoneInfoNotFoundError, ValueError, OSError):
            pass
    return f"{utc.date()} (UTC)"


def kept_sector(chosen: str | None, clicked: str | None, df: pd.DataFrame) -> str | None:
    """The sector whose holdings stay open: the one just clicked, else the one chosen before.
    It closes when the current rows leave it no dollars, so a filter change that drops it
    closes it."""
    pick = clicked or chosen
    return pick if pick in set(sector_totals(df)["sector"]) else None


def sector_holdings_title(sector: str, count: int, n: int = 25) -> str:
    return f"Top {n} of {count:,} holdings in {sector}" if count > n else f"Holdings in {sector}"


def sector_label(cents: int, whole: int) -> str:
    return f"{fmt_money(cents)} ({pct(cents, whole)})"


def sector_table(df: pd.DataFrame, sort: tuple[str, bool] | None = None) -> pd.DataFrame:
    """Sector and Share (of the stock dollars) in bar order, no Total row (the stock dollars
    above are the total). Empty when there are no stocks. `sort` reorders the sectors by their
    dollars or names; "No sector" stays last."""
    t = sector_totals(df)
    if t.empty:
        return pd.DataFrame(columns=["Sector", "Share"])
    whole = int(t["value_cents"].sum())
    t = sort_frame(t, SECTOR_COLUMNS, sort, pin_last=("sector", [NO_SECTOR]))
    return pd.DataFrame(
        {
            "Sector": t["sector"].to_numpy(),
            "Share": t["value_cents"].map(lambda v: pct(int(v), whole)).to_numpy(),
        }
    )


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


def top_names(df: pd.DataFrame, n: int = 25) -> pd.DataFrame:
    """Largest underlying securities across all funds and direct holdings.

    Rows with a security ID are grouped by it, so the same company held directly and through
    three funds is one line. Single stocks only: funds, trusts, private funds, look-through
    tails, bond groups, cash and Other are left out.
    """
    named = single_names(with_holding(df))
    if named.empty:
        return pd.DataFrame(columns=["name", "value_cents", "share", "held_through", "funds"])
    total = int(df["value_cents"].sum())
    g = (
        named.groupby("security_id")
        .agg(
            name=("holding_name", "first"),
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


def classify_message(description: str, still_unclassified: bool, reason: str | None) -> str:
    """The line after a save. It names the holding by its description, never an identifier."""
    name = clean_text(description)
    if still_unclassified:
        return f"{name} is still Unclassified: {reason}"
    return f"Classified: {name}."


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


def private_equity_body(base: dict) -> dict:
    """The body of the one-click Private Equity choice: what the Rows route sends for one row
    (asset class and weight 1.0), no proxy, confirmed. `base` carries how the holding is matched
    (`classify_body`'s keys, or a saved entry's own key); only proxy, rows and status are set."""
    return {**base, "proxy": None, "rows": [{"asset_class": PRIVATE_EQUITY, "weight": 1.0}],
            "status": "confirmed"}  # fmt: skip


def is_plain_private_equity(entry: dict) -> bool:
    """True when a saved entry has no proxy, status confirmed and exactly one row whose only
    filled fields are asset class Private Equity and a weight: it opens as the Private Equity
    choice. Anything else (a sector, an estimate, two rows) opens as Rows."""
    rows = entry.get("rows") or []
    if entry.get("proxy") or entry.get("status") != "confirmed" or len(rows) != 1:
        return False
    filled = {k: v for k, v in rows[0].items() if v is not None and str(v).strip() != ""}
    return set(filled) == {"asset_class", "weight"} and filled["asset_class"] == PRIVATE_EQUITY


def exposures_frame(payload: dict) -> pd.DataFrame:
    """The engine's `/exposures` answer (`{columns, rows}`) as a data frame."""
    return pd.DataFrame(payload["rows"], columns=payload["columns"])


# --- the Projection view (task 4.3) ---------------------------------------------------------------
# The view's form is a dict of what the boxes hold: people (each age, retire_year, plan_to_age,
# ss, ss_age), savings, mode ("dollars" or "percent"), withdrawal, sliders. The body sent to the
# engine, the form read back from a saved plan, and every sentence the view shows are made here,
# from the engine's own numbers. Nothing here imports from projection/.
SLIDER_KEYS = ("stocks", "bonds", "bills", "inflation")
SLIDER_LABELS = {
    "stocks": "Stocks: compounded yearly return",
    "bonds": "Bonds: compounded yearly return",
    "bills": "Cash: compounded yearly return",
    "inflation": "Inflation: compounded yearly rise in prices",
}
PERSON_BOXES = ("age", "retire_year", "plan_to_age", "ss", "ss_age")
BOX_LABELS = {
    "age": ("Your age", "Spouse's age"),
    "retire_year": ("Retirement year", "Spouse's retirement year"),
    "plan_to": ("Plan to age", "Spouse's plan to age"),
    "ss": ("Social Security a year (today's $)", "Spouse's Social Security a year (today's $)"),
    "ss_age": ("Social Security starts at age", "Spouse's Social Security starts at age"),
}  # fmt: skip
LEFT_OUT = (
    "Taxes: the withdrawal is what you take out before tax.",
    "Pensions and other income.",
    "A survivor rule: a person's Social Security stops at their plan-to age and the withdrawal "
    "does not drop.",
    "A mortality model: the question is whether the money lasts to the plan-to age.",
    "Social Security above your withdrawal is not reinvested: that year takes nothing out and "
    "adds nothing.",
    "International holdings behave like US ones.",
    "All bonds behave like 10-year Treasuries.",
    "Bad years come singly: picking years independently breaks up runs such as 1929 to 1932.",
    "Higher inflation leaves returns as they were, so it is a pure loss.",
)
CITATIONS = (
    'Returns and inflation: Damodaran, A., "Historical Returns on Stocks, Bonds and Bills: '
    '1928-2025", NYU Stern School of Business, https://pages.stern.nyu.edu/~adamodar/',
    "Inflation: U.S. Bureau of Labor Statistics, CPI-U (not seasonally adjusted), via Federal "
    "Reserve Bank of St. Louis, FRED series CPIAUCNS.",
)


NEW_PERSON = {"age": None, "retire_year": None, "plan_to_age": 95, "ss": 0, "ss_age": 67}


def blank_plan() -> dict:
    """The plan on the page before anything is set: no people, no withdrawal."""
    return {
        "people": None, "savings": 0, "mode": "dollars", "withdrawal": None, "sliders": {},
        "filter": None, "from_plan": None, "scenario": None,
    }  # fmt: skip


def _cents(dollars) -> int:
    from decimal import ROUND_HALF_UP, Decimal

    return int((Decimal(str(dollars)) * 100).to_integral_value(ROUND_HALF_UP))


def box_name(index: int, key: str) -> str:
    """The label of a person's box in the form's own words ("Your age", "Spouse's age")."""
    return BOX_LABELS[key][min(index, 1)]


def plan_ready(plan: dict) -> bool:
    """Whether the plan on the page can be run: its people are set with an age and a retirement
    year each, and the withdrawal has an amount."""
    people = plan.get("people")
    if not people or plan.get("withdrawal") is None:
        return False
    return all(p.get(k) is not None for p in people for k in ("age", "retire_year"))


def slider_home(averages: dict, key: str) -> float:
    """Where a slider stands at history: the compounded average, to the two decimals it shows."""
    return round(averages[key]["compounded"], 2)


def moved_sliders(values: dict, averages: dict) -> dict:
    """The sliders off their home, to two decimals (a step of 0.01 leaves float dust). Those at
    home are left out: that is what is sent to the engine, for a run and for the card."""
    return {k: round(v, 2) for k, v in values.items() if round(v, 2) != slider_home(averages, k)}


def projection_body(form: dict, averages: dict, this_year: int) -> dict:
    """The body of POST /projection/run: birth years, cents, one withdrawal kind. A slider that
    stands at its average (to two decimals) is not sent."""
    dollars = form["mode"] == "dollars"
    moved = moved_sliders(form["sliders"], averages)
    return {
        "people": [
            {
                "birth_year": this_year - int(p["age"]),
                "retire_year": int(p["retire_year"]),
                "plan_to_age": int(p["plan_to_age"]),
                "ss_cents": _cents(p["ss"]),
                "ss_start_age": int(p["ss_age"]),
            }
            for p in form["people"]
        ],
        "savings_cents": _cents(form["savings"]),
        "withdrawal_cents": _cents(form["withdrawal"]) if dollars else None,
        "withdrawal_percent": None if dollars else float(form["withdrawal"]),
        "sliders": moved,
    } | (
        ({"filter": form["filter"]} if form.get("filter") else {})
        | ({"scenario": dict(form["scenario"])} if form.get("scenario") else {})
        | ({"from_plan": form["from_plan"]} if form.get("from_plan") else {})
    )  # fmt: skip


def plan_content(form: dict, averages: dict, this_year: int) -> dict:
    """The body without `from_plan`: what a plan is, as a saved plan holds it. "Changed", "Inputs
    changed" and what a save stores all compare and send this."""
    return {k: v for k, v in projection_body(form, averages, this_year).items() if k != "from_plan"}


def form_from_plan(plan: dict, this_year: int) -> dict:
    """The form a saved plan fills: ages, whole dollars."""
    percent = plan.get("withdrawal_percent") is not None
    return {
        "people": [
            {
                "age": this_year - p["birth_year"], "retire_year": p["retire_year"],
                "plan_to_age": p["plan_to_age"], "ss": p["ss_cents"] // 100,
                "ss_age": p["ss_start_age"],
            }
            for p in plan["people"]
        ],
        "savings": plan["savings_cents"] // 100,
        "mode": "percent" if percent else "dollars",
        "withdrawal": plan["withdrawal_percent"] if percent else plan["withdrawal_cents"] // 100,
        "sliders": dict(plan.get("sliders") or {}),
        "filter": plan.get("filter"),
        "from_plan": plan.get("from_plan"),
        "scenario": dict(plan["scenario"]) if plan.get("scenario") else None,
    }  # fmt: skip


def slider_label(key: str) -> str:
    return SLIDER_LABELS[key]


SLIDER_MIN, SLIDER_MAX = -5.0, 20.0  # the assumptions boxes' range


def taken_value(typed: float | None, in_use: float) -> float:
    """The value in use after something was typed in the box: the typed value to two decimals,
    or, for an emptied box or a value outside the slider's range, the value that was in use."""
    if typed is None or not SLIDER_MIN <= typed <= SLIDER_MAX:
        return in_use
    return round(float(typed), 2)


def history_line(avg: dict, years: list[int]) -> str:
    return (
        f"History {years[0]} to {years[1]}: {avg['compounded']:.2f}% compounded "
        f"({avg['simple']:.2f}% simple average)"
    )


def success_text(rate: float) -> str:
    """Whole percent; "more than 99%" and "less than 1%" in place of 100 and 0 unless exact."""
    if rate >= 1:
        return "100%"
    if rate <= 0:
        return "0%"
    p = rate * 100
    if p >= 99.5:
        return "more than 99%"
    if p < 0.5:
        return "less than 1%"
    return f"{int(p + 0.5)}%"


def projection_headline(result: dict, body: dict) -> str:
    head = (
        f"{success_text(result['success_rate'])} of {result['paths']:,} simulated futures last to"
    )
    people = body["people"]
    if len(people) == 1:
        text = f"{head} age {people[0]['plan_to_age']}"
    else:
        a, b = (ages[-1] for ages in result["ages"])
        text = f"{head} {result['years'][-1]}, when you are {a} and your spouse is {b}"
    s = result.get("scenario")
    if s:
        stretch = f"with {stretch_phrase(s['key'])} starting at age {s['age']}"
        without = success_text(s["without_success_rate"])
        if len(people) == 1:
            text += f" {stretch}. Without it: {without}."
        else:  # after the two ages the stretch gets its own sentence, or it reads as the spouse's
            text += f". That is {stretch}; without it: {without}."
    return text


def whole_dollars(cents: int) -> str:
    """Whole dollars, half up, from integer cents."""
    sign = "-" if cents < 0 else ""
    return f"{sign}${(abs(int(cents)) + 50) // 100:,}"


def retirement_year(body: dict, this_year: int) -> int:
    return max(min(p["retire_year"] for p in body["people"]), this_year)


NO_AMOUNT = "–"  # a year before retirement has no withdrawal


def projection_table(result: dict, body: dict, today: bool):
    """Every year, first to last. One "Age" column: the first person's age, or with a spouse both
    ("58 / 55"). "Withdrawn from portfolio" is the planned withdrawal after Social Security (the
    middle of the futures where they differ), a dash before retirement; then the percentiles."""
    years = result["years"]
    kind = "today" if today else "nominal"
    ages = result["ages"]
    if len(ages) > 1:
        age = [" / ".join(str(a[i]) for a in ages) for i in range(len(years))]
    else:
        age = list(ages[0])
    cols = {
        "Year": list(years),
        "Age": age,
        "Withdrawn from portfolio": [
            NO_AMOUNT if c is None else whole_dollars(c) for c in result["withdrawn"][kind]
        ],
    }
    data = result[kind]
    for label, q in (("10th percentile", "p10"), ("Median", "p50"), ("90th percentile", "p90")):
        cols[label] = [whole_dollars(c) for c in data[q]]
    return pd.DataFrame(cols)


def projection_markers(body: dict, this_year: int) -> list[tuple[int, str]]:
    """(your age, label) of the retirement year (the earlier) and each Social Security start,
    none for an amount of 0. The axis is the first person's age."""
    first = body["people"][0]["birth_year"]
    out = [(retirement_year(body, this_year) - first, "Retirement")]
    for i, p in enumerate(body["people"]):
        if p["ss_cents"] > 0:
            label = "Social Security" if i == 0 else "Spouse's Social Security"
            out.append((p["birth_year"] + p["ss_start_age"] - first, label))
    return out


def marker_groups(markers: list[tuple[int, str]], lo: int, hi: int) -> list[tuple[int, str]]:
    """One (x, label) per year: markers in the same year share a line and a label ("Retirement
    and Social Security"). A marker outside the chart's ages is left out."""
    by_x: dict[int, list[str]] = {}
    for x, label in markers:
        if lo <= x <= hi:
            by_x.setdefault(x, []).append(label)
    return [(x, " and ".join(labels)) for x, labels in sorted(by_x.items())]


MARKER_COLOR = "rgb(214,69,39)"  # red-orange: the median and band are blue; set, not themed


def hover_heads(result: dict, body: dict) -> list[str]:
    """The first line of the hover bubble for each year: "Age 72 (2040)", and with a spouse
    "Age 72, spouse 69 (2040)"."""
    out = []
    for i, year in enumerate(result["years"]):
        ages = [a[i] for a in result["ages"]]
        who = f"Age {ages[0]}" + (f", spouse {ages[1]}" if len(ages) > 1 else "")
        out.append(f"{who} ({year})")
    return out


BAND_COLOR = "rgba(230,159,0,0.30)"  # amber: legible on a light and a dark page


def stress_band(result: dict, heads: list[str]) -> tuple[int, int, str] | None:
    """(first index, last index, legend text) of the plan's years the stress test covers."""
    s = result.get("scenario")
    if not s:
        return None
    ys = result["years"]
    inside = [i for i, y in enumerate(ys) if s["start_year"] <= y <= s["end_year"]]
    if not inside:
        return None
    text = f"{stretch_phrase(s['key'])} ({years_text(s['first_year'], s['last_year'])})"
    return inside[0], inside[-1], text[0].upper() + text[1:]


def projection_figure(result: dict, body: dict, this_year: int, today: bool):
    import plotly.graph_objects as go

    data = result["today"] if today else result["nominal"]
    ages = result["ages"][0]
    unit = "Today's dollars" if today else "Nominal dollars"
    heads = hover_heads(result, body)
    n = len(ages)
    fig = go.Figure()
    # The axis is a category axis whose categories are the bubble's first line ("Age 72
    # (2040)"), so the bubble's title is that line; the ticks are relabelled with the age. The
    # band is one filled shape that takes no hover. The bubble's rows are three traces in the
    # order wanted: 90th percentile, median, 10th percentile.
    dollars = {q: [v / 100 for v in data[q]] for q in ("p10", "p50", "p90")}
    fig.add_trace(go.Scatter(x=[*heads, *heads[::-1]], y=[*dollars["p90"], *dollars["p10"][::-1]],
                             mode="lines", line={"width": 0}, fill="toself",
                             fillcolor="rgba(31,119,180,0.2)", name="10th to 90th percentile",
                             hoverinfo="skip"))  # fmt: skip
    for q, label, width in (("p90", "90th percentile", 0), ("p50", "Median", 2),
                            ("p10", "10th percentile", 0)):  # fmt: skip
        rows = [f"{label}  {whole_dollars(data[q][i])}" for i in range(n)]
        line = {"width": width, **({"color": "rgb(31,119,180)"} if width else {})}
        fig.add_trace(go.Scatter(x=heads, y=dollars[q], mode="lines", line=line,
                                 name=label, showlegend=(q == "p50"), customdata=rows,
                                 hovertemplate="%{customdata}<extra></extra>"))  # fmt: skip
    # Each label is set upright along its own line, to the left of it, at the top: its box is
    # a line's width wide, so it cannot reach another marker's line or label, and markers in
    # one year are one line with one label. On a category axis a position is the year's index.
    for x, label in marker_groups(projection_markers(body, this_year), ages[0], ages[-1]):
        at = x - ages[0]
        fig.add_vline(x=at, line_dash="dot", line_color=MARKER_COLOR)
        fig.add_annotation(x=at, y=1, xref="x", yref="paper", text=label, textangle=-90,
                           showarrow=False, xanchor="right", yanchor="top", xshift=-2)  # fmt: skip
    band = stress_band(result, heads)
    if band:
        fig.add_shape(type="rect", xref="x", yref="paper", x0=band[0], x1=band[1], y0=0, y1=1,
                      fillcolor=BAND_COLOR, line={"width": 0}, layer="below")  # fmt: skip
        fig.add_trace(go.Scatter(x=[heads[0]], y=[None], mode="markers", hoverinfo="skip",
                                 marker={"symbol": "square", "size": 12, "color": BAND_COLOR},
                                 name=band[2]))  # fmt: skip
    fig.update_layout(yaxis_title=unit, yaxis_tickprefix="$", yaxis_tickformat=",.0f",
                      height=380, margin={"t": 20, "b": 40}, hovermode="x unified",
                      legend={"orientation": "h", "y": -0.25})  # fmt: skip
    fig.add_trace(go.Scatter(x=[ages[0], ages[-1]], y=[None, None], xaxis="x2", mode="markers",
                             showlegend=False, hoverinfo="skip"))  # fmt: skip
    # The category axis carries the bubble's title but shows nothing; a plain age axis lies over
    # it (a tick label on a category axis would replace the title when the pointer is on it).
    fig.update_xaxes(type="category", range=[0, n - 1], showticklabels=False, ticks="")
    fig.update_layout(xaxis2={"overlaying": "x", "side": "bottom", "range": [ages[0], ages[-1]],
                              "title": "Your age", "showgrid": False, "zeroline": False})  # fmt: skip  # noqa: E501
    return fig


def mix_card(mix: dict | None, answer: dict, inflation: float) -> dict | None:
    """What the sidebar shows above the sliders, from the engine's answer to
    GET /projection/mix-return: the figure, its difference from history (None while the two show
    the same to two decimals) with its direction, and the small line with the shares and the
    figure after inflation (of `inflation`, the box's value)."""
    if not mix:
        return None
    now, then = round(answer["compounded"], 2), round(answer["history"], 2)
    return {
        "figure": f"{now:.2f}%",
        "diff": f"{now - then:+.2f} vs history" if now != then else None,
        "up": None if now == then else now > then,
        "line": (
            f"Your mix ({mix_shares(mix)}), {answer['after_inflation']:.2f}% "
            f"after inflation of {inflation:.2f}%."
        ),
    }


def flash_step(last: str | None, n: int, figure: str) -> tuple[int, bool]:
    """The flash counter: it rises, and the figure flashes, only when the figure's text differs
    from the one drawn last. Nothing was drawn before on opening, so that does not flash."""
    if last is not None and last != figure:
        return n + 1, True
    return n, False


FLASH = "rgb(255,221,87)"
FLASH_TEXT = "rgb(31,31,31)"  # dark on the yellow in both themes


def figure_html(figure: str, n: int, flash: bool) -> str:
    """The big figure. Only text the page computed goes in. While it flashes the background fades
    from yellow to nothing and the text from dark to the theme's; the animation's name carries
    the counter so each change starts it again."""
    css = (
        f"@keyframes mixflash{n} {{ 0% {{ background-color: {FLASH}; color: {FLASH_TEXT}; }} "
        f"50% {{ background-color: {FLASH}; color: {FLASH_TEXT}; }} "
        f"100% {{ background-color: rgba(255,221,87,0); color: inherit; }} }}"
    )
    anim = f"animation: mixflash{n} 1.8s ease-out;" if flash else ""
    return (
        f"<style>{css}</style>"
        f'<div id="mixfig" style="font-size:2.25rem;line-height:1.3;border-radius:6px;'
        f'padding:0 6px;display:inline-block;{anim}">{figure}</div>'
    )


NOT_READY = "Set the lines marked above to run the plan."
INPUTS_CHANGED = "Inputs changed. Press Run plan to update."
PRESS_RUN = "Press Run plan to see the result."
SET_PEOPLE = "Set your retirement, and optionally your spouse's."
SET_WITHDRAWAL = "Set your withdrawal needs."
SERIES_NAMES = {"stocks": "Stocks", "bonds": "Bonds", "bills": "Cash", "inflation": "Inflation"}


ALL_OPEN = "All open accounts"
START_CAPTION = "Saved filters are made on Portfolio: Included, Change, Save this selection as."


def start_sentence(start_cents: int, name: str | None = None, counts: tuple | None = None) -> str:
    """Line 1. With no saved filter: all open accounts. With one: its name and how many of the
    open accounts it counts (the name is the person's text, shown as typed)."""
    if name is None:
        return (
            f"Starting balance **{fmt_money(start_cents)}**. "
            "All open accounts, as of your latest statements."
        )
    n, m = counts
    return (
        f"Starting balance **{fmt_money(start_cents)}**. Saved filter *{md_text(name)}*: "
        f"{n} of {m} open accounts, as of your latest statements."
    )


def start_refused(sentence: str) -> str:
    """Line 1 when the plan's saved filter is gone or selects nothing: the engine's sentence."""
    return f"Starting balance: {sentence}"


MIX_DASH = "Your mix compounds at **–** a year."


def start_choice_text(answer: dict) -> str:
    """Under the modal's dropdown: the balance and the accounts counted for the choice."""
    return (
        f"Starting balance **{fmt_money(answer['start_cents'])}** · "
        f"{answer['accounts']} of {answer['open_accounts']} open accounts"
    )


def mix_shares(mix: dict) -> str:
    return " · ".join(
        f"{SERIES_NAMES[k]} {round(mix[k] * 100)}%" for k in ("stocks", "bonds", "bills")
    )


def mix_sentence(mix: dict, answer: dict, moved: dict, averages: dict) -> str:
    """Line 2, two sentences in one bullet, the second on its own line. The first: the mix with
    its shares, what it compounds at (with the signed difference from history only when a return
    is moved) and the figure after inflation. The second: the three returns in use, "Historical
    returns" while none is moved, "Your assumed returns" once any is. A moved inflation shows
    only in the first sentence. From the engine's GET /projection/mix-return."""
    now, then = round(answer["compounded"], 2), round(answer["history"], 2)
    returns = [k for k in ("stocks", "bonds", "bills") if k in moved]
    vs = f" ({round(now - then, 2) + 0:+.2f} vs history)" if returns else ""
    inflation = moved.get("inflation", slider_home(averages, "inflation"))
    label = "Your assumed returns" if returns else "Historical returns"
    used = ", ".join(
        f"{SERIES_NAMES[k]} {moved.get(k, slider_home(averages, k)):.2f}%"
        for k in ("stocks", "bonds", "bills")
    )
    return (
        f"Your mix ({mix_shares(mix)}) compounds at **{now:.2f}%** a year{vs}, "
        f"**{answer['after_inflation']:.2f}%** after inflation of {inflation:.2f}%.  \n"
        f"{label}: {used}."
    )


def person_sentence(p: dict, index: int, this_year: int) -> str:
    you = index == 0
    start = f"Your age is {p['age']}." if you else f"Your spouse is {p['age']}."
    if p["retire_year"] <= this_year:
        retire = "Already retired."
    else:
        retire = f"{'You plan' if you else 'Plans'} to retire in {p['retire_year']}."
    ss = (
        f" with Social Security of ${p['ss']:,} a year from age {p['ss_age']}"
        if p["ss"]
        else " with no Social Security"
    )
    return f"{start} {retire} Plan to age {p['plan_to_age']}{ss}."


def people_sentence(people: list | None, this_year: int) -> str:
    if not people:
        return SET_PEOPLE
    return " ".join(person_sentence(p, i, this_year) for i, p in enumerate(people))


def savings_sentence(savings: int) -> str:
    return f"You plan to save **${savings:,}** a year until retirement starts."


def withdrawal_sentence(mode: str, value) -> str:
    if value is None:
        return SET_WITHDRAWAL
    if mode == "dollars":
        return f"You want to withdraw **${value:,}** a year, in today's dollars, before tax."
    return (
        f"You want to withdraw **{value:g}%** of the balance at the start of retirement, "
        "rising with inflation after that."
    )


def mix_line(mix: dict) -> str:
    return (
        f"stocks {mix['stocks'] * 100:.1f}%, bonds {mix['bonds'] * 100:.1f}%, "
        f"cash {mix['bills'] * 100:.1f}%"
    )


def unmapped_line(unmapped_cents: int, total_cents: int) -> str | None:
    if unmapped_cents <= 0:
        return None
    return (
        f"{fmt_money(unmapped_cents)} ({pct(unmapped_cents, total_cents)}) is in Alternatives, "
        "Other and Unclassified. They have no return history of their own and follow the mix "
        "of the rest."
    )


# --- plans (task 4.7) -----------------------------------------------------------------------------
DEFAULT_PLAN = "Default"
PLAN_NOT_SAVED = "This plan is not saved."


PLANS_LEFT_OUT = "A saved plan in the file could not be read and is left out of the list."


def without_from_plan(body: dict | None) -> dict | None:
    return None if body is None else {k: v for k, v in body.items() if k != "from_plan"}


def plan_heading(name: str | None, changed: bool) -> str:
    """The heading: "Default", the saved plan's name, or the name and "(changed)"."""
    if name is None:
        return f"Retirement plan: {DEFAULT_PLAN}"
    return f"Retirement plan: {md_text(name)}" + (" (changed)" if changed else "")


def would_lose(name: str | None, changed: bool, filled: bool) -> str | None:
    """The sentence when opening a plan would lose what is on the page, else None."""
    if name is not None:
        return f"Your changes to {md_text(name)} are not saved." if changed else None
    return PLAN_NOT_SAVED if filled else None


# --- stress tests (task 4.8) ----------------------------------------------------------------------
STRETCH_PHRASES = {
    "depression": "the Great Depression", "seventies": "the 1970s inflation",
    "dotcom": "the dot-com bust", "crisis2008": "the 2008 financial crisis",
    "y2022": "the year 2022",
}  # fmt: skip
NO_STRESS = "Stress test: none."
STRESS_NEEDS_AGE = "Set your age first: the stress test starts at an age."
STRESS_NOTE = "Those years are used as they happened; your assumptions do not change them."


def stretch_phrase(key: str) -> str:
    return STRETCH_PHRASES.get(key, key)


def years_text(first: int, last: int) -> str:
    return str(first) if first == last else f"{first}\u2013{last}"


def stress_sentence(scenario: dict | None, stretches: list[dict], first_age: int | None,
                    this_year: int) -> str:  # fmt: skip
    """ "Stress test: the Great Depression (1929–1932) starting at age 60 (2028)."; none: "none"."""
    if not scenario:
        return NO_STRESS
    found = next((x for x in stretches if x["key"] == scenario["key"]), None)
    when = "" if found is None else f" ({years_text(found['first_year'], found['last_year'])})"
    if found is not None and found["first_year"] == found["last_year"]:
        when = ""
    year = "" if first_age is None else f" ({this_year - first_age + scenario['age']})"
    return (
        f"Stress test: {stretch_phrase(scenario['key'])}{when} starting at age "
        f"{scenario['age']}{year}."
    )


def stretch_option(x: dict) -> str:
    return (
        f"{x['label']} ({x['first_year']}\u2013{x['last_year']})"
        if (x["first_year"] != x["last_year"])
        else x["label"]
    )


def _pct(v: float) -> str:
    t = f"{v:.1f}"
    if float(t) == 0:
        t = t.lstrip("-")
    return t.replace("-", "\u2212") + "%"


def stretch_caption(x: dict) -> str:
    """ "Stocks: −8.3%, −25.1%. Inflation: 0.6%, −6.4%.": the years as they happened."""
    return (
        "Stocks: "
        + ", ".join(_pct(y["stocks"]) for y in x["years"])
        + ". Inflation: "
        + ", ".join(_pct(y["inflation"]) for y in x["years"])
        + "."
    )


def stress_start_age(plan: dict, this_year: int) -> tuple[int, int, int] | None:
    """(box opens on, lowest, highest) for the stress test's starting age: the plan's value, else
    your age in your retirement year (your age now if retired). None until your age is set."""
    people = plan.get("people")
    if not people or people[0].get("age") is None:
        return None
    age, to = int(people[0]["age"]), int(people[0]["plan_to_age"])
    retire = [p["retire_year"] for p in people if p.get("retire_year") is not None]
    home = age + (max(min(retire), this_year) - this_year if retire else 0)
    now = plan["scenario"]["age"] if plan.get("scenario") else home
    return max(age, min(to, now)), age, to


def taken_age(typed, in_use: int, lo: int, hi: int) -> int:
    """The age in use after something was typed: the typed age, or, for an emptied box or an age
    outside the plan's years, the age that was in use."""
    if typed is None or not lo <= typed <= hi:
        return in_use
    return int(typed)
