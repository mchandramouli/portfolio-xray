"""Streamlit app. Run with `portfolio ui`. Reads only; the CLI imports files."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import plotly.express as px
import streamlit as st

from portfolio_xray.config import load_config
from portfolio_xray.ui import queries as q

DATA_DIR = Path(os.environ.get("PORTFOLIO_DATA_DIR", "data"))
st.set_page_config(page_title="Portfolio X-Ray", layout="wide")


def main() -> None:
    db = DATA_DIR / "portfolio.db"
    if not db.exists():
        st.title("Portfolio X-Ray")
        st.info("No data yet. Import a file: `portfolio import <file>`")
        return
    conn = q.connect_readonly(db)
    cfg = load_config(DATA_DIR / "config" / "config.yaml")

    st.session_state.setdefault("path", [])
    st.session_state.setdefault(
        "nav", 0
    )  # bumps on every move so the table never keeps a stale selection

    opts = q.account_options(conn)
    with st.sidebar:
        st.header("Filters")
        labels = dict(zip(opts["account_key"], opts["label"], strict=True))
        sel_acc = st.multiselect("Account", list(labels), format_func=labels.get)
        sel_type = st.multiselect("Account type", sorted(opts["account_type"].unique()))
        sel_inst = st.multiselect("Institution", sorted(opts["institution"].unique()))
    filters = q.Filters(tuple(sel_acc), tuple(sel_type), tuple(sel_inst))
    sig = (filters.accounts, filters.account_types, filters.institutions)
    if st.session_state.get("filters") != sig:  # a filter change resets the drill
        st.session_state["filters"] = sig
        st.session_state["path"] = []
        st.session_state["nav"] += 1
    df = q.load_exposures(conn, filters)

    st.title("Portfolio X-Ray")
    if df.empty:
        st.info("Nothing matches these filters.")
        return

    drill_tab, coverage_tab = st.tabs(["Allocation", "Coverage"])
    with drill_tab:
        drill(df)
    with coverage_tab:
        coverage(conn, df, cfg)


def drill(df) -> None:
    path = q.effective_path(df, st.session_state["path"])
    total = int(df["value_cents"].sum())

    crumbs = q.breadcrumb(path)
    cols = st.columns(len(crumbs) + 1)
    for i, (label, keep) in enumerate(crumbs):
        if cols[i].button(label, key=f"crumb{i}", disabled=(i == len(crumbs) - 1)):
            st.session_state["path"] = q.drill_up(path, keep)
            st.session_state["nav"] += 1
            st.rerun()

    level = q.next_level(df, path)
    sub = q.apply_path(df, path)
    here = int(sub["value_cents"].sum())
    st.caption(
        f"Level: **{q.LEVEL_LABELS.get(level, 'Holdings')}**. "
        "The chart is a picture of this level and is not clickable. "
        "Click a table row to go deeper, or a breadcrumb to go back."
    )
    c1, c2 = st.columns(2)
    c1.metric("Value here", q.fmt_money(here))
    c2.metric("Share of portfolio", q.pct(here, total))

    if level is None:
        st.info("Last level reached: these are the source holdings.")
        st.dataframe(
            sub[["source_holding", "underlying_name", "method", "value_cents"]], hide_index=True
        )
        return

    kids = q.level_children(df, path, level)
    left, right = st.columns([3, 2])
    with left:
        plot = kids[kids["value_cents"] > 0]  # a treemap cannot draw negative areas
        if len(plot):
            fig = px.treemap(
                plot, path=[px.Constant("here"), level], values="value_cents",
                hover_data={"value_cents": ":,d"},
            )  # fmt: skip
            st.plotly_chart(fig, use_container_width=True)
        if len(kids) != len(plot):
            st.caption("Negative values (shorts, margin debt) are in the table, not the chart.")
    with right:
        shown = kids.assign(
            value=kids["value_cents"].map(q.fmt_money),
            share=kids["value_cents"].map(lambda v: q.pct(int(v), here)),
        )[[level, "value", "share"]]
        event = st.dataframe(
            shown, hide_index=True, on_select="rerun", selection_mode="single-row",
            key=f"tbl{st.session_state['nav']}", use_container_width=True,
        )  # fmt: skip
        rows = event.selection.rows if event else []
        if rows:
            st.session_state["path"] = q.drill_down(df, path, str(kids.iloc[rows[0]][level]))
            st.session_state["nav"] += 1
            st.rerun()

    st.subheader("Contributors")
    contrib = (
        sub.groupby(["underlying_name", "source_holding", "method"], as_index=False)["value_cents"]
        .sum()
        .sort_values("value_cents", ascending=False)
        .head(25)
    )
    contrib["value"] = contrib["value_cents"].map(q.fmt_money)
    st.dataframe(
        contrib[["underlying_name", "source_holding", "method", "value"]], hide_index=True,
        use_container_width=True,
    )  # fmt: skip


def coverage(conn, df, cfg) -> None:
    total = int(df["value_cents"].sum())
    st.subheader("Dollars by method")
    m = q.method_share(df)
    m["value"] = m["value_cents"].map(q.fmt_money)
    st.dataframe(m[["method", "value", "share"]], hide_index=True)
    est, _ = q.estimate_share(df)
    if est:
        st.info(
            f"Estimates: {q.fmt_money(est)} ({q.pct(est, total)}) is classified from override "
            "entries marked `estimate`, judged from a fund's name. Check the plan's fact sheet."
        )
    unc = int(df.loc[df["method"] == "unclassified", "value_cents"].sum())
    if unc:
        st.warning(
            f"Unclassified: {q.fmt_money(unc)} ({q.pct(unc, total)}). Expected in Phase 1: funds "
            "with no provider category and plan funds stay here until look-through (Phase 2) or an "
            "override in overrides.yaml."
        )
        why = q.unclassified_reasons(conn)
        why["value"] = why["value_cents"].map(q.fmt_money)
        st.dataframe(why[["account", "holding", "reason", "value"]], hide_index=True)

    st.subheader("Accounts")
    a = q.account_table(conn)
    a["value"] = a["value_cents"].map(q.fmt_money)
    a["cash_included"] = a["cash_included"].map({1: "yes", 0: "NOT INCLUDED"})
    st.dataframe(
        a[["account", "institution", "account_type", "statement_date", "status",
           "cash_included", "value"]],
        hide_index=True,
    )  # fmt: skip
    for w in q.warnings(conn, date.today(), cfg.stale_account_days, cfg.mixed_dates_days):
        st.warning(w)
    held = q.held_snapshots(conn)
    if held:
        st.error(f"{held} snapshot(s) held after a sharp drop: portfolio review list")
    counts = q.review_count(conn)
    if counts:
        st.subheader("Review queue")
        st.write({k: v for k, v in sorted(counts.items())})


main()
