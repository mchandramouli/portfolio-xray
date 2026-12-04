"""Streamlit app. Run with `portfolio ui`.

The page has no database and no data folder: everything it shows or changes goes through the
engine's local API (`engine/client.py`). If the engine is not reachable it says so and tries
again; nothing else in the page can fail that way.
"""

from __future__ import annotations

import os

import pandas as pd
import plotly.express as px
import streamlit as st

from portfolio_xray.engine.client import EngineClient, EngineError, EngineUnreachable
from portfolio_xray.ui import frames as fr
from portfolio_xray.ui.views import processing, review, setup

st.set_page_config(page_title="Portfolio X-Ray", layout="wide")
RETRY_SECONDS = 3


def main() -> None:
    os.umask(0o077)
    st.title("Portfolio X-Ray")
    client = EngineClient()
    try:
        state = client.state()
    except (EngineUnreachable, EngineError):
        engine_down()
        return
    build_navigation(client, state).run()


def engine_down() -> None:
    """The engine is not answering (starting, stopping or stopped): say so and try again."""

    @st.fragment(run_every=RETRY_SECONDS)
    def retry() -> None:
        st.warning(
            "The engine is not answering. It may be starting or restarting. "
            "This page tries again every few seconds."
        )
        if EngineClient().is_up():
            st.rerun(scope="app")

    retry()


def build_navigation(client: EngineClient, state: dict):
    """The five views through Streamlit's own page navigation. With no SEC contact there is one
    page, Setup, and Streamlit draws no menu for a single page. Otherwise one menu at the top of
    every view; Portfolio is left out of it until processed data exists."""
    if not state["contact_set"]:
        return st.navigation(
            [st.Page(lambda: setup.contact_panel(client), title="Setup", url_path="setup")],
            position="top",
        )
    has_data = bool(state["counts"]["current_snapshots"])
    pages = {
        "processing": st.Page(
            lambda: view_processing(client, state, has_data), title="Processing",
            url_path="processing", default=True,
        ),
        "app_settings": st.Page(
            lambda: view_app_settings(client, state), title="App settings", url_path="app-settings"
        ),
        "account_settings": st.Page(
            lambda: view_account_settings(client), title="Account settings",
            url_path="account-settings",
        ),
    }  # fmt: skip
    order = ["processing", "app_settings", "account_settings"]
    if has_data:
        pages["portfolio"] = st.Page(
            lambda: view_portfolio(client), title="Portfolio", url_path="portfolio"
        )
        order.insert(1, "portfolio")
    st.session_state["_pages"] = pages
    return st.navigation([pages[k] for k in order], position="top")


def go(name: str) -> None:
    """Move to a view by name (the buttons on Processing set `goto`)."""
    st.switch_page(st.session_state["_pages"][name])


def view_processing(client: EngineClient, state: dict, has_data: bool) -> None:
    if target := st.session_state.pop("goto", None):
        go(target)
    review.show_message()
    processing.render(client, state["inbox"], has_data=has_data)
    review.files_needing_name(client)
    review.needs_review(client)


def view_app_settings(client: EngineClient, state: dict) -> None:
    setup.contact_settings(client)
    setup.key_panel(client, state)
    setup.purge_panel(client)


def view_account_settings(client: EngineClient) -> None:
    review.show_message()
    review.account_settings(client)


def view_portfolio(client: EngineClient) -> None:
    review.show_message()
    st.session_state.setdefault("path", [])
    st.session_state.setdefault(
        "nav", 0
    )  # bumps on every move so the table never keeps a stale selection

    opts = pd.DataFrame(client.get("/filters"))
    with st.sidebar:
        st.header("Filters")
        labels = dict(zip(opts["account_key"], opts["label"], strict=True))
        sel_acc = st.multiselect("Account", list(labels), format_func=labels.get)
        sel_type = st.multiselect("Account type", sorted(opts["account_type"].unique()))
        sel_inst = st.multiselect("Institution", sorted(opts["institution"].unique()))
    sig = (tuple(sel_acc), tuple(sel_type), tuple(sel_inst))
    if st.session_state.get("filters") != sig:  # a filter change resets the drill
        st.session_state["filters"] = sig
        st.session_state["path"] = []
        st.session_state["nav"] += 1
    df = fr.exposures_frame(
        client.get("/exposures", account=sel_acc, account_type=sel_type, institution=sel_inst)
    )

    if df.empty:
        st.info("Nothing matches these filters.")
        return

    drill_tab, sectors_tab, names_tab, overlap_tab, coverage_tab, classify_tab = st.tabs(
        ["Allocation", "Sectors", "Top names", "Overlap", "Coverage", "Classify"]
    )
    with drill_tab:
        drill(df)
    with sectors_tab:
        sectors(df)
    with names_tab:
        top_names(df)
    with overlap_tab:
        overlap(df)
    with coverage_tab:
        coverage(client, df)
    with classify_tab:
        classify(client)


def drill(df) -> None:
    path = fr.effective_path(df, st.session_state["path"])
    total = int(df["value_cents"].sum())

    crumbs = fr.breadcrumb(df, path)
    parts = st.columns([1] * len(crumbs) + [max(1, 8 - len(crumbs))])  # the last is spacing
    for i, (label, keep) in enumerate(crumbs):
        last = i == len(crumbs) - 1
        if parts[i].button(label if last else f"{label} >", key=f"crumb{i}", disabled=last):
            st.session_state["path"] = fr.drill_up(path, keep)
            st.session_state["nav"] += 1
            st.rerun()

    level = fr.next_level(df, path)
    sub = fr.apply_path(df, path)
    here = int(sub["value_cents"].sum())
    st.caption(
        f"Level: **{fr.LEVEL_LABELS.get(level, 'Holdings')}**. "
        "The chart is a picture of this level and does nothing when clicked. "
        "To go deeper, tick a row in the table; to go back, click a part of the path above."
    )
    c1, c2 = st.columns(2)
    c1.metric("Value here", fr.fmt_money(here))
    c2.metric("Share of portfolio", fr.pct(here, total))

    if level is None:
        st.info("Last level reached: these are the source holdings.")
        st.dataframe(
            sub[["source_holding", "underlying_name", "method", "value_cents"]], hide_index=True
        )
        return

    kids = fr.level_children(df, path, level)
    left, right = st.columns([3, 2])
    with left:
        plot = kids[kids["value_cents"] > 0]  # a treemap cannot draw negative areas
        if len(plot):
            st.plotly_chart(
                fr.level_chart(plot, level),
                width="stretch",
                config=fr.CHART_CONFIG,
                key=f"chart{st.session_state['nav']}",
            )
        if len(kids) != len(plot):
            st.caption("Negative values (shorts, margin debt) are in the table, not the chart.")
    with right:
        shown = fr.drill_table(kids, level, here)
        event = st.dataframe(
            shown, hide_index=True, on_select="rerun", selection_mode="single-row",
            key=f"tbl{st.session_state['nav']}", width="stretch",
        )  # fmt: skip
        rows = event.selection.rows if event else []
        if rows:
            st.session_state["path"] = fr.drill_down(df, path, str(kids.iloc[rows[0]][level]))
            st.session_state["nav"] += 1
            st.rerun()

    top, count, not_shown = fr.contributors(sub)
    st.subheader(fr.contributors_title(count))
    top["Value"] = top["value_cents"].map(fr.fmt_money)
    st.dataframe(
        top[["underlying_name", "source_holding", "method", "Value", "Share"]].rename(
            columns={"underlying_name": "Holding", "source_holding": "Source holding",
                     "method": "Method"}
        ),
        hide_index=True, width="stretch",
    )  # fmt: skip
    if count > len(top):
        st.caption(
            f"The other {count - len(top):,} rows add up to {fr.fmt_money(not_shown)}. "
            f"Shown plus not shown is {fr.fmt_money(here)}, the value of this level."
        )


def sectors(df) -> None:
    stocks, total = fr.stock_dollars(df), int(df["value_cents"].sum())
    st.subheader("Sectors")
    if not stocks:
        st.info("There are no stocks under the current filters.")
        return
    c1, c2 = st.columns(2)
    c1.metric("Stock dollars", fr.fmt_money(stocks))
    c2.metric("Share of portfolio", fr.pct(stocks, total))
    st.plotly_chart(
        fr.sector_chart(fr.sector_totals(df)),
        width="stretch",
        config=fr.CHART_CONFIG,
        key="sector_chart",
    )
    st.dataframe(fr.sector_table(df), hide_index=True, width="stretch", key="sector_table")
    st.caption(
        "Stocks are the US Equity and Intl Equity dollars, funds looked through included. Bonds, "
        "cash, alternatives and Unclassified holdings are not included. A holding you classify "
        "as a stock on the Classify tab is included from then on, under No sector if you gave "
        "it no sector."
    )


def top_names(df) -> None:
    st.subheader(f"Top 25 of {fr.name_count(df):,} names" if fr.name_count(df) > 25 else "Names")
    st.caption(
        "One line per company across every fund and direct holding. Funds that could not be "
        "looked through, bond groups, cash and long-tail names are not single names."
    )
    t = fr.top_names(df, 25)
    if t.empty:
        st.info("No look-through data yet. Import statements with the SEC contact set.")
        return
    t["value"] = t["value_cents"].map(fr.fmt_money)
    st.dataframe(
        t[["name", "value", "share", "held_through", "funds"]].rename(
            columns={"name": "Name", "value": "Value", "share": "Share",
                     "held_through": "Held via", "funds": "Through"}
        ),
        hide_index=True,
        key="top_names_table",
    )  # fmt: skip
    parts = fr.name_totals(df, 25)
    st.markdown(f"**Total of these {len(t)}:** {fr.fmt_money(parts['top'])}")
    st.markdown(
        f"- **Other single names:** {fr.fmt_money(parts['other_singles'])}\n"
        "- **Not single names** (funds not looked through, bond groups, cash, long-tail "
        f"names): {fr.fmt_money(parts['not_single'])}"
    )
    st.caption(f"These three add up to the portfolio total, {fr.fmt_money(parts['total'])}.")


def overlap(df) -> None:
    st.subheader("Fund overlap")
    st.caption(
        "Share of the smaller fund's stock dollars that sit in names the other also holds "
        "(100 on the diagonal). Only funds that were looked through appear."
    )
    m = fr.overlap_matrix(df)
    if len(m) < 2:
        st.info("Overlap needs at least two funds that were looked through.")
        return
    fig = px.imshow(
        m.astype(float).round(0), text_auto=".0f", color_continuous_scale="Blues",
        zmin=0, zmax=100, aspect="auto",
    )  # fmt: skip
    st.plotly_chart(fig, key="overlap_chart")


def coverage(client: EngineClient, df) -> None:
    total = int(df["value_cents"].sum())
    st.subheader("How each dollar was classified")
    st.caption(
        "Every dollar is counted once, by the first of these that could identify it. The "
        "total is the portfolio total under the current filters."
    )
    table = fr.method_table(df)
    for method, text in zip(table["Method"], table["What it means"], strict=True):
        if text:  # one plain line per method that appears, then the numbers
            st.markdown(f"- **{method}**: {text}")
    st.dataframe(
        table[["Method", "Value", "Share"]], hide_index=True, width="stretch",
        key="method_table",
    )  # fmt: skip
    est, _ = fr.estimate_share(df)
    if est:
        st.info(
            f"Estimates: {fr.fmt_money(est)} ({fr.pct(est, total)}) is classified from override "
            "entries marked `estimate`, judged from a fund's name. Check the plan's fact sheet."
        )
    unc = int(df.loc[df["method"] == "unclassified", "value_cents"].sum())
    if unc:
        st.warning(
            f"Unclassified: {fr.fmt_money(unc)} ({fr.pct(unc, total)}). Funds with no category "
            "and plan funds with no proxy stay here until an override is saved on the Classify tab."
        )
        why = pd.DataFrame(client.get("/coverage/unclassified"))
        why["value"] = why["value_cents"].map(fr.fmt_money)
        st.dataframe(why[["account", "holding", "reason", "value"]], hide_index=True)

    for w in client.get("/warnings"):
        st.warning(w)
    counts = client.get("/review/counts")
    if counts["held_snapshots"]:
        st.error(
            f"{counts['held_snapshots']} snapshot{'' if counts['held_snapshots'] == 1 else 's'} "
            "held after a sharp drop: confirm or "
            "discard them on the Processing view."
        )
    if counts["by_kind"]:
        st.subheader("Review queue")
        st.write({k: v for k, v in sorted(counts["by_kind"].items())})

    with st.expander("Details", expanded=False):
        share = fr.share_by_method_group(df)
        st.metric(
            "Dollars classified by look-through, proxy or manual entry",
            f"{share['resolved']:.1f}%",
        )
        known, stock_total = fr.market_type_coverage(df)
        if stock_total:
            st.metric(
                "Look-through stock dollars with a developed/emerging value (US counts as US)",
                fr.pct(known, stock_total),
            )
        cov = pd.DataFrame(
            client.get("/coverage/lookthrough"),
            columns=["fund", "oldest", "newest", "value_cents", "tail_cents", "other_cents"],
        )
        lt = fr.lookthrough_table(cov)
        if len(lt):
            st.subheader("Look-through by fund")
            st.caption(
                "Filing dates are per fund and can differ between funds. 'Tail' is the share "
                "left in 'Other (N names)' rows; 'Other' is the netted derivatives and short "
                "positions."
            )
            st.dataframe(lt, hide_index=True)
            for f in lt.loc[lt["flag"] != "", "fund"]:
                st.warning(
                    f"{f}: Other/Derivatives is over 10% of the fund; its look-through is thin."
                )
            dates = fr.dollars_by_filing_date(df)
            dates["value"] = dates["value_cents"].map(fr.fmt_money)
            st.subheader("Dollars by filing date")
            st.dataframe(dates[["data_as_of", "value"]], hide_index=True)

        st.subheader("Accounts")
        a = pd.DataFrame(client.get("/coverage/accounts"))
        a["value"] = a["value_cents"].map(fr.fmt_money)
        a["cash_included"] = a["cash_included"].map({1: "yes", 0: "NOT INCLUDED"})
        st.dataframe(
            a[["account", "institution", "account_type", "statement_date", "status",
               "cash_included", "value"]],
            hide_index=True,
        )  # fmt: skip


ROW_FIELDS = [
    "asset_class", "weight", "region", "market_type", "cap", "style", "sector", "bond_type",
    "maturity_bucket", "alt_type",
]  # fmt: skip
ASSET_CLASSES = (
    "US Equity", "Intl Equity", "US Bonds", "Intl Bonds", "Cash", "Alternatives",
    "Private Equity", "Other",
)  # fmt: skip


def rows_from_editor(frame) -> list[dict]:
    """Rows the user filled in; empty cells are left out."""
    out = []
    for rec in frame.to_dict("records"):
        row = {k: v for k, v in rec.items() if v is not None and v == v and str(v).strip() != ""}
        if row.get("asset_class"):
            out.append(row)
    return out


def classify(client: EngineClient) -> None:
    """Classify Unclassified holdings. Saving is a call to the engine, which writes the
    overrides file and reclassifies the current snapshots."""
    if msg := st.session_state.pop("classify_msg", None):
        st.success(msg)
    held = pd.DataFrame(client.get("/unclassified"))
    if held.empty:
        st.info("Nothing is Unclassified.")
        return
    held = fr.held_frame(held)
    names = [fr.holding_label(r) for r in held.to_dict("records")]
    st.caption("Tick a row to choose that holding below, or pick one from the list.")
    event = st.dataframe(
        held[["symbol", "cusip", "description", "value", "reason"]], hide_index=True,
        on_select="rerun", selection_mode="single-row", key="cl_table", width="stretch",
    )  # fmt: skip
    rows = event.selection.rows if event else []
    if rows and st.session_state.get("cl_last_row") != rows[0]:
        st.session_state["cl_pick"] = rows[0]  # the table chose; the dropdown shows it
    st.session_state["cl_last_row"] = rows[0] if rows else None
    if st.session_state.get("cl_pick", 0) >= len(names):
        st.session_state["cl_pick"] = 0  # the list got shorter after a save
    pick = st.selectbox("Holding", range(len(names)), format_func=names.__getitem__, key="cl_pick")
    mode = st.radio("Classify by", ["Proxy ticker", "Rows"], horizontal=True, key="cl_mode")
    status = st.selectbox("Status", ["confirmed", "estimate"], key="cl_status")
    proxy, rows = None, None
    if mode == "Proxy ticker":
        proxy = st.text_input("Public fund ticker to classify it as", key="cl_proxy").strip()
    else:
        st.caption("Asset classes: " + ", ".join(ASSET_CLASSES))
        rows = rows_from_editor(
            st.data_editor(
                pd.DataFrame([{f: None for f in ROW_FIELDS} | {"weight": 1.0}]),
                num_rows="dynamic",
                hide_index=True,
                key="cl_rows",
            )  # fmt: skip
        )
    if st.button("Save", key="cl_save"):
        r = held.iloc[pick]
        if mode == "Proxy ticker" and not proxy or mode == "Rows" and not rows:
            st.error("Enter a proxy ticker, or at least one row with an asset class.")
            return
        # the engine decides how a holding is matched: symbol, else CUSIP, else description
        body = fr.classify_body(r.to_dict(), proxy, rows, status)
        try:
            res = client.post("/classify", body)
        except EngineError as e:
            st.error(f"Not saved: {e}")
            return
        except EngineUnreachable:
            st.error("Not saved: the engine is not answering.")
            return
        st.session_state["classify_msg"] = f"Saved {res['saved']}. " + (
            f"Still Unclassified: {res['reason']}" if res["still_unclassified"] else "Classified."
        )
        st.session_state["path"] = []
        st.session_state["nav"] += 1
        st.rerun()


main()
