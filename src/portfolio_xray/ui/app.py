"""Streamlit app. Run with `portfolio ui`.

The page has no database and no data folder: everything it shows or changes goes through the
engine's local API (`engine/client.py`). If the engine is not reachable it says so and tries
again; nothing else in the page can fail that way.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager

import pandas as pd
import plotly.express as px
import streamlit as st

from portfolio_xray.engine.client import EngineClient, EngineError, EngineUnreachable
from portfolio_xray.ui import frames as fr
from portfolio_xray.ui.views import processing as import_view
from portfolio_xray.ui.views import projection, review, setup

st.set_page_config(page_title="Portfolio X-Ray", layout="wide")
RETRY_SECONDS = 3
NO_PICK = "(none)"  # the saved-filter dropdown's first entry
# Seconds added inside every "working" spinner. Zero in use; a test sets it so an action lasts
# long enough to be seen (the spinner itself only appears after Streamlit's own half second).
UI_DELAY = float(os.environ.get("PORTFOLIO_UI_DELAY") or 0)


@contextmanager
def working(text: str):
    """Say what the page is doing while the block runs: `st.spinner` with a sentence, drawn where
    the caller is drawing the result."""
    with st.spinner(text):
        if UI_DELAY:
            time.sleep(UI_DELAY)
        yield


# Selection modes of the three clickable tables. A click on a column header is reported as a
# column and no cell, and the browser's own sorting is off, so the page sorts (frames.sort_frame).
# In cell-only mode a header click also reported the first row of the new order (3.36b).
CLICK_MODES = ["single-cell", "single-column"]


def table_sort(name: str, sig=None):
    """The sort of table `name`, (shown header, ascending) or None. A sort stored under another
    `sig` (Allocation's path) is out of date and reads as None."""
    saved = st.session_state.get(f"sort_{name}")
    return saved[1] if saved and saved[0] == sig else None


def sortable_table(name, display, columns, sort, *, sig=None, key="", height="auto", scope="app"):
    """Draw `display` (already in sorted order, columns named as in `columns`) with an arrow on
    the sorted header. A header click sets the sort for `name` and reruns on a fresh widget, so
    the same header can be clicked again to reverse it. Returns the clicked row's position in
    `display`, or None. `scope` is what a header click reruns: "fragment" inside a tab drawn as
    a fragment, "app" elsewhere."""
    n = st.session_state.get(f"sortn_{name}", 0)
    shown = display.rename(columns=fr.header_labels(columns, sort))
    event = st.dataframe(
        shown, hide_index=True, on_select="rerun", selection_mode=CLICK_MODES,
        key=f"{key}_{n}", width="stretch", height=height,
    )  # fmt: skip
    for col in event.selection.columns if event else []:
        if header := fr.header_column(col, columns):
            st.session_state[f"sort_{name}"] = (sig, fr.click_sort(sort, header, columns))
            st.session_state[f"sortn_{name}"] = n + 1
            st.rerun(scope=scope)
    cells = event.selection.cells if event else []
    return cells[0] if cells else None


def main() -> None:
    os.umask(0o077)
    st.title("Portfolio X-Ray")
    st.markdown(fr.LINK_CSS, unsafe_allow_html=True)  # the one style rule for every link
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
    """The six views through Streamlit's own page navigation. With no SEC contact there is one
    page, Setup, and Streamlit draws no menu for a single page. Otherwise one menu at the top of
    every view; Portfolio and Projection are left out of it until processed data exists."""
    if not state["contact_set"]:
        return st.navigation(
            [st.Page(lambda: setup.contact_panel(client), title="Setup", url_path="setup")],
            position="top",
        )
    has_data = bool(state["counts"]["current_snapshots"])
    pages = {
        "import": st.Page(
            lambda: view_import(client, state, has_data), title="Import",
            url_path="import", default=True,
        ),
        "app_settings": st.Page(
            lambda: view_app_settings(client, state), title="App settings", url_path="app-settings"
        ),
        "account_settings": st.Page(
            lambda: view_account_settings(client), title="Account settings",
            url_path="account-settings",
        ),
    }  # fmt: skip
    order = ["import", "app_settings", "account_settings"]
    if has_data:
        pages["portfolio"] = st.Page(
            lambda: view_portfolio(client), title="Portfolio", url_path="portfolio"
        )
        pages["projection"] = st.Page(
            lambda: projection.render(client), title="Projection", url_path="projection"
        )
        order[1:1] = ["portfolio", "projection"]
    st.session_state["_pages"] = pages
    return st.navigation([pages[k] for k in order], position="top")


def go(name: str) -> None:
    """Move to a view by name (the buttons on Import set `goto`)."""
    st.switch_page(st.session_state["_pages"][name])


def view_import(client: EngineClient, state: dict, has_data: bool) -> None:
    if target := st.session_state.pop("goto", None):
        go(target)
    review.show_message()
    import_view.render(client, state["inbox"], has_data=has_data)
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

    options = client.get("/filters")
    try:
        saved = client.get("/saved-filters")
    except (EngineError, EngineUnreachable):
        saved = []
    sel = st.session_state.setdefault("sel", fr.copy_selection(fr.EMPTY_SELECTION))
    sig = (tuple(sel["accounts"]), tuple(sel["account_types"]), tuple(sel["institutions"]))
    if st.session_state.get("filters") != sig:  # a change of selection resets the drill
        st.session_state["filters"] = sig
        st.session_state["path"] = []
        st.session_state["nav"] += 1
    df = fr.with_holding(  # one holding per identifier; the shown name is worked out once here
        fr.exposures_frame(
            client.get("/exposures", account=sig[0], account_type=sig[1], institution=sig[2])
        )
    )
    total = int(df["value_cents"].sum()) if not df.empty else 0
    a, b = st.columns([8, 1], vertical_alignment="center")
    with a.container(key="incl_line"):  # drawn larger by the link rule's last line
        st.markdown(fr.included_line(sel, saved, options, total))
    if b.button("Change", key="incl_change", type="tertiary"):
        st.session_state["incl_n"] = st.session_state.get("incl_n", 0) + 1
        filters_modal(client, options, saved)

    if df.empty:
        st.info(fr.NOTHING_MATCHES)
        return

    drill_tab, sectors_tab, names_tab, overlap_tab, coverage_tab, classify_tab = st.tabs(
        ["Allocation", "Sectors", "Top names", "Overlap", "Coverage", "Classify"],
        default=st.session_state.pop("open_tab", None),
        key="portfolio_tabs",
    )  # the import status panel's "Classify holdings" opens the Classify tab
    with drill_tab:
        drill(df)
    with sectors_tab:
        sectors(df)
    with names_tab:
        top_names(df)
    with overlap_tab:
        overlap(df)
    with coverage_tab:
        coverage(df)
    with classify_tab:
        classify(client)


@st.dialog("Accounts included")
def filters_modal(client, options: list[dict], saved: list[dict]) -> None:
    """The selection in a modal: a saved filter to start from, the three boxes, Apply, Clear all,
    and below a line the name to save it under and, with a saved filter chosen, its deletion.
    Boxes sit on keys that change each time the modal opens, so closing it any other way
    forgets what was changed; they start from the view's selection."""
    ss = st.session_state
    n = ss["incl_n"]
    labels = {o["account_key"]: o["label"] for o in options}
    types = sorted({o["account_type"] for o in options})
    insts = sorted({o["institution"] for o in options})
    k = {name: f"fm_{n}_{name}" for name in ("pick", "acc", "type", "inst", "name", "ok")}
    names = [f["name"] for f in saved]
    if k["acc"] not in ss:  # the view's selection, what is still there to choose
        sel = ss["sel"]
        ss[k["acc"]] = [a for a in sel["accounts"] if a in labels]
        ss[k["type"]] = [t for t in sel["account_types"] if t in types]
        ss[k["inst"]] = [i for i in sel["institutions"] if i in insts]
        ss[k["pick"]] = NO_PICK

    def pick_one() -> None:  # a saved filter fills the three boxes with what it selects now
        if ss[k["pick"]] == NO_PICK:
            return
        flt = fr.applied_filter(saved[names.index(ss[k["pick"]])], labels, types, insts)
        ss[k["acc"]], ss[k["type"]], ss[k["inst"]] = (
            flt["accounts"], flt["account_types"], flt["institutions"],
        )  # fmt: skip

    def clear_all() -> None:
        ss[k["acc"]], ss[k["type"]], ss[k["inst"]], ss[k["pick"]] = [], [], [], NO_PICK

    if saved:
        st.selectbox("Saved filter", [NO_PICK, *names], key=k["pick"], on_change=pick_one)
    acc = st.multiselect("Account", list(labels), format_func=labels.get, key=k["acc"])
    c1, c2 = st.columns(2)  # side by side so the whole modal fits a laptop window
    typ = c1.multiselect("Account type", types, key=k["type"])
    inst = c2.multiselect("Institution", insts, key=k["inst"])
    chosen = {"accounts": list(acc), "account_types": list(typ), "institutions": list(inst)}
    a, b = st.columns(2)
    if a.button("Apply", type="primary", key=f"fm_{n}_apply"):
        ss["sel"] = chosen
        st.rerun()
    b.button("Clear all", key=f"fm_{n}_clear", on_click=clear_all)
    st.divider()
    n1, n2 = st.columns([3, 1], vertical_alignment="bottom")
    name = n1.text_input("Save this selection as", key=k["name"]).strip()
    empty = fr.selection_is_empty(chosen)
    if n2.button("Save", key=f"fm_{n}_save", disabled=not name or empty):
        try:
            client.post("/saved-filters", {"name": name, "accounts": chosen["accounts"],
                                           "account_types": chosen["account_types"],
                                           "institutions": chosen["institutions"]})  # fmt: skip
        except (EngineError, EngineUnreachable) as e:
            st.error(str(e))
        else:
            ss["sel"] = chosen
            st.rerun()
    pick = ss.get(k["pick"], NO_PICK)
    if pick != NO_PICK:
        d1, d2 = st.columns([3, 2], vertical_alignment="center")
        sure = d1.checkbox(f"Yes, delete {fr.md_text(pick)}", key=k["ok"])
        if d2.button("Delete saved filter", key=f"fm_{n}_delete", disabled=not sure):
            try:
                client.delete_saved_filter(pick)
            except (EngineError, EngineUnreachable) as e:
                st.error(str(e))
            else:
                st.rerun()  # the selection stays; the line shows its counts if it was the name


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
        "To go deeper, click a row in the table; to go back, click a part of the path above."
    )
    c1, c2 = st.columns(2)
    c1.metric("Value here", fr.fmt_money(here))
    c2.metric("Share of portfolio", fr.pct(here, total))

    if level is None:
        st.info("Last level reached: these are the source holdings.")
        st.dataframe(
            sub[["source_holding", "holding_name", "method", "value_cents"]].rename(
                columns={"holding_name": "underlying_name"}
            ),
            hide_index=True,
        )
        return

    kids = fr.level_children(df, path, level)
    names = fr.holding_names(df)
    left, right = st.columns([3, 2])
    with left:
        plot = kids[kids["value_cents"] > 0]  # a treemap cannot draw negative areas
        if len(plot):
            st.plotly_chart(
                fr.level_chart(plot, level, names),
                width="stretch",
                config=fr.CHART_CONFIG,
                key=f"chart{st.session_state['nav']}",
            )
        if len(kids) != len(plot):
            st.caption("Negative values (shorts, margin debt) are in the table, not the chart.")
    with right:
        cols = fr.drill_columns(level)
        sig = st.session_state[
            "nav"
        ]  # every move (drill, breadcrumb, filter) starts at the default
        sort = table_sort("alloc", sig)
        ordered = fr.sort_frame(kids, cols, sort)
        click = sortable_table(
            "alloc", fr.drill_table(ordered, level, here, names), cols, sort, sig=sig,
            key=f"tbl{st.session_state['nav']}",
        )  # fmt: skip
        if click is not None:  # a click on a row: the row as shown, not as first listed
            value = str(ordered.iloc[click[0]][level])  # a holding's key, not its shown name
            st.session_state["path"] = fr.drill_down(df, path, value)
            st.session_state["nav"] += 1
            st.rerun()

    top, count, not_shown = fr.contributors(sub)
    st.subheader(fr.contributors_title(count))
    top["Value"] = top["value_cents"].map(fr.fmt_money)
    st.dataframe(
        top[["holding_name", "held_through", "methods", "Value", "Share"]].rename(
            columns={"holding_name": "Holding", "held_through": "Held through",
                     "methods": "Method"}
        ),
        hide_index=True, width="stretch",
    )  # fmt: skip
    if count > len(top):
        st.caption(
            f"The other {count - len(top):,} rows add up to {fr.fmt_money(not_shown)}. "
            f"Shown plus not shown is {fr.fmt_money(here)}, the value of this level."
        )


def scroll_to(heading: str) -> None:
    """Scroll the holdings title into view, smoothly, once the holdings table under it is drawn.
    A one-pixel `st.iframe` holding one script; the script holds the title text and nothing else
    of the user's. Drawn only on the run that follows a sector click (see `sectors`), after the
    table, and the script waits (up to three seconds) for that table before it moves."""
    import json

    js = json.dumps(heading)
    n = st.session_state.get("scroll_n", 0) + 1  # a new body each time, so a second click on the
    st.session_state["scroll_n"] = n  # same sector is a changed element and runs the script
    st.iframe(
        f"<script>/*{n}*/const t={js};const d=window.parent.document;let tries=0;"
        "const go=()=>{const h=[...d.querySelectorAll('h3')].find(x=>x.textContent.trim()===t);"
        "const panel=h&&h.closest('[role=tabpanel]');"
        "const table=h&&panel&&[...panel.querySelectorAll('[data-testid=stDataFrame]')]"
        ".find(x=>h.compareDocumentPosition(x)&4);"
        "if(table){h.scrollIntoView({block:'start',behavior:'smooth'});}"
        "else if(++tries<60){setTimeout(go,50);}};go();</script>",
        height=1,
    )


@st.fragment
def sectors(df) -> None:
    """The Sectors tab, drawn as a fragment: a click on it (a sector, a header) reruns this tab
    only. `df` is the frame the last full run fetched; a filter change is a full run."""
    stocks, total = fr.stock_dollars(df), int(df["value_cents"].sum())
    st.subheader("Sectors")
    st.caption(
        "Stocks are the US Equity and Intl Equity dollars, funds looked through included. Bonds, "
        "cash, alternatives and Unclassified holdings are not included. A holding you classify "
        "as a stock on the Classify tab is included from then on, under No sector if you gave "
        "it no sector. Click a sector's row to list its holdings."
    )
    if not stocks:
        st.info("There are no stocks under the current filters.")
        return
    c1, c2 = st.columns(2)
    c1.metric("Stock dollars", fr.fmt_money(stocks))
    c2.metric("Share of portfolio", fr.pct(stocks, total))
    sort = table_sort("sectors")
    table = fr.sector_table(df, sort)
    chart_col, table_col = st.columns([3, 2])
    with chart_col:
        st.plotly_chart(
            fr.sector_chart(fr.sector_totals(df)),
            width="stretch",
            config=fr.CHART_CONFIG,
            key="sector_chart",
        )
    pick = st.session_state.get("sector_pick_n", 0)  # a click redraws the table on a new key
    with table_col:
        click = sortable_table(
            "sectors", table, fr.SECTOR_COLUMNS, sort, height="content",
            key=f"sector_table{st.session_state['nav']}_{pick}", scope="fragment",
        )  # fmt: skip
    clicked = str(table.iloc[click[0]]["Sector"]) if click is not None else None
    if clicked is not None:
        # The grid keeps its selected cell across reruns, so `click` would be set on every later
        # run (a name typed in the sidebar would scroll the page). Take the click once: open the
        # sector, flag one scroll, and redraw the grid on a fresh key with nothing selected.
        st.session_state["open_sector"] = clicked
        st.session_state["scroll_once"] = True
        st.session_state["sector_pick_n"] = pick + 1
        st.rerun(scope="fragment")
    sector = fr.kept_sector(st.session_state.get("open_sector"), clicked, df)
    st.session_state["open_sector"] = sector  # stays open under every sort until another is chosen
    if sector is None:
        return
    st.caption(f"Holdings in {sector} are listed below.")
    with working("Loading holdings…"):
        top, count, not_shown = fr.sector_holdings(df, sector)
        title = fr.sector_holdings_title(sector, count)
        top["Value"] = top["value_cents"].map(fr.fmt_money)
    st.subheader(title)
    st.dataframe(
        top[["holding_name", "Value", "Share"]].rename(
            columns={"holding_name": f"Sector: {sector}"}
        ),
        hide_index=True, width="stretch",
    )  # fmt: skip
    if count > len(top):
        st.caption(
            f"The other {count - len(top):,} holdings add up to {fr.fmt_money(not_shown)}. "
            f"Shown plus not shown is {fr.fmt_money(int(top['value_cents'].sum()) + not_shown)}, "
            f"the {sector} bar."
        )
    if st.session_state.pop("scroll_once", False):  # the one run after a click, table drawn
        scroll_to(title)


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


def coverage(df) -> None:
    st.subheader("How each dollar was classified")
    st.markdown(
        "This table shows how each dollar of your portfolio was classified. The legend under it "
        "explains each method. After you classify a holding on the Classify tab, come back here "
        "to see the Unclassified share fall."
    )
    table = fr.method_table(df)
    st.dataframe(
        table[["Method", "Value", "Share"]], hide_index=True, width="stretch",
        key="method_table",
    )  # fmt: skip
    for method, text in zip(table["Method"], table["What it means"], strict=True):
        if text:  # the legend: one line per method shown
            st.markdown(f"- **{method}**: {text}")


ROW_FIELDS = [
    "asset_class", "weight", "region", "market_type", "cap", "style", "sector", "bond_type",
    "maturity_bucket", "alt_type",
]  # fmt: skip


def rows_from_editor(frame) -> list[dict]:
    """Rows the user filled in; empty cells are left out."""
    out = []
    for rec in frame.to_dict("records"):
        row = {k: v for k, v in rec.items() if v is not None and v == v and str(v).strip() != ""}
        if row.get("asset_class"):
            out.append(row)
    return out


# After OK the page is put back where it was at the click. The full rerun is for a moment only a
# window high, and the browser then drops the page to the top, so the script holds the position
# for about two seconds. A wheel, touch move, scroll key or pointer press by the user after OK
# moves the position it holds to where the user has scrolled to: it never pulls the user back, and
# it still undoes a drop to the top that comes after the user's scroll.
KEEP_SCROLL = (
    "<script>const d=window.parent.document;if(!window.parent.__keepScroll){"
    "window.parent.__keepScroll=1;let at=null;"
    "const mainEl=()=>d.querySelector('[data-testid=stMain]');"
    # the page's scroll at the last press while no modal is open: opening the modal can shorten the
    # page, and the browser then clamps the scroll before OK is pressed
    "d.addEventListener('pointerdown',ev=>{const m=mainEl();"
    "if(m&&!d.querySelector('[role=dialog]'))at=m.scrollTop;},true);"
    "d.addEventListener('pointerdown',ev=>{"
    "const b=ev.target.closest&&ev.target.closest('[role=dialog] button');"
    "const m=mainEl();"
    "if(!b||b.textContent.trim()!=='OK'||!m)return;"
    "let top=at===null?m.scrollTop:at,last=-1e9,n=0;"
    "const ends=['wheel','touchmove','keydown','pointerdown'];"
    "const user=e=>{if(e.type==='pointerdown'&&b.contains(e.target))return;"
    "if(e.type==='keydown'&&!['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' ']"
    ".includes(e.key))return;last=performance.now();};"
    "setTimeout(()=>ends.forEach(t=>d.addEventListener(t,user,true)),0);"
    "const tick=()=>{const tall=m.scrollHeight-m.clientHeight>=top;"
    "if(performance.now()-last<250){top=m.scrollTop;}"
    "else if(tall&&m.scrollTop!==top){m.scrollTop=top;}"
    "if(++n<80)setTimeout(tick,25);else ends.forEach(t=>d.removeEventListener(t,user,true));};"
    "setTimeout(tick,25);},true);}</script>"
)


@st.fragment
def classify(client: EngineClient) -> None:
    """Classify Unclassified holdings, and change or remove the saved ones. The tab is two
    tables: a click on a row of either opens the form in a modal (`classify_dialog`). Saving is a
    call to the engine, which writes the overrides file and reclassifies the current snapshots.
    Drawn as a fragment so a sort or a click reruns this tab only; a save or a remove changes
    the dollars on every tab, so after OK it reruns the whole view (`finish_classify`).
    Every table key carries a counter that a click bumps, so the click is acted on once and a
    second click on the same row opens the modal again."""
    st.session_state.pop("cl_outcome", None)  # an outcome left by an earlier session is stale
    # A remove makes the page shorter or longer by a table row or two when the modal closes, and
    # the browser's scroll anchoring would move the page by the same amount. The page must be
    # where the user left it, so anchoring is off for the page.
    st.html("<style>[data-testid=stMain]{overflow-anchor:none}</style>")
    # Closing the modal after a save redraws the whole view, which is for a moment only a window
    # high, so the browser puts the page at the top. This puts it back where it was at OK.
    st.iframe(KEEP_SCROLL, height=1)
    msg = st.session_state.pop("classify_msg", None)  # {"text", "done"}
    held = pd.DataFrame(client.get("/unclassified"))
    saved = fr.saved_frame(client.get("/classifications"))
    n = st.session_state.get("cl_n", 0)
    place(msg)  # the result of the last save or remove, once, at the top
    opened = None  # (holding row, saved entry): what a click this run asks the modal to show
    if held.empty:
        st.info("Nothing is Unclassified.")
    else:
        held = fr.held_frame(held)
        st.caption("Click a row to classify that holding.")
        sort = table_sort("classify")
        ordered = fr.sort_frame(held, fr.CLASSIFY_COLUMNS, sort)
        click = sortable_table(
            "classify", ordered[["symbol", "cusip", "description", "value", "reason"]],
            fr.CLASSIFY_COLUMNS, sort, key=f"cl_table{n}", scope="fragment",
        )  # fmt: skip
        if click is not None:
            opened = (ordered.iloc[click[0]], None)
    st.subheader("Saved classifications")
    if saved.empty:
        st.caption("Nothing is saved yet. A classification you save is listed here.")
    else:
        st.caption(
            "Click a row to change or remove it. A saved classification that applies to nothing "
            "you hold is listed too."
        )
        sort = table_sort("saved")
        ordered = fr.sort_frame(saved, fr.SAVED_COLUMNS, sort)
        click = sortable_table(
            "saved", fr.saved_table(ordered), fr.SAVED_COLUMNS, sort, key=f"cl_saved{n}",
            scope="fragment",
        )  # fmt: skip
        if click is not None:
            opened = (None, ordered.iloc[click[0]])
    if opened is not None:
        st.session_state["cl_n"] = n + 1  # the next draw of the tables has nothing selected
        st.session_state.pop("cl_entered", None)
        st.session_state["cl_draw"] = st.session_state.get("cl_draw", 0) + 1
        row, entry = opened
        title = fr.clean_text(row["description"] if entry is None else entry["holding"])
        st.dialog(title, width="large", dismissible=False)(classify_modal)(client, row, entry, n)


def place(msg) -> None:
    """Draw the message of the last save or remove once."""
    if msg and not msg["done"]:
        st.success(msg["text"])
        msg["done"] = True


def finish_classify(message: str, n: int) -> None:
    st.session_state["classify_msg"] = {"text": message, "done": False}
    st.session_state["cl_n"] = n + 1
    st.session_state["path"] = []
    st.session_state["nav"] += 1
    st.rerun()


def classify_modal(client, row, entry, n: int) -> None:
    """The body of the modal: the form for the holding in `row` (an Unclassified row) or for the
    saved `entry` (with Remove), then "Saving…"/"Removing…", then the engine's answer with OK.
    A click inside a modal reruns this function only, so the engine is called only while
    `cl_outcome` is not yet set, and the outcome stays in session state until OK. What was
    entered is kept in `cl_entered`: after a failure the form is drawn again from it."""
    out = st.session_state.get("cl_outcome")
    slot = st.empty()  # the form, the line, then the result in its place: no moment with none
    if out is None:
        with slot.container():
            action, values = classify_fields(entry)
            need = {"Proxy ticker": values["proxy"], "Rows": values["rows"]}
            if action == "save" and not need.get(values["mode"], True):
                st.error("Enter a proxy ticker, or at least one row with an asset class.")
                action = None
        if action is None:
            return
        st.session_state["cl_entered"] = values
        if entry is not None:  # the entry's own key: the same match, so it is replaced
            name = entry["holding"]
            body = {entry["key"]: entry["value"], "proxy": values["proxy"] or None,
                    "rows": values["rows"] or None, "status": values["status"]}  # fmt: skip
            if values["mode"] == fr.PRIVATE_EQUITY:
                body = fr.private_equity_body({entry["key"]: entry["value"]})
        else:
            # the engine decides how a holding is matched: symbol, else CUSIP, else description
            name = row["description"]
            body = fr.classify_body(row.to_dict(), values["proxy"], values["rows"],
                                    values["status"])  # fmt: skip
            if values["mode"] == fr.PRIVATE_EQUITY:
                body = fr.private_equity_body(fr.classify_body(row.to_dict(), "", None, ""))
        if action == "save":
            slot.info("Saving…")
            what, call = "Not saved", lambda: client.post("/classify", body)
            say = lambda res: fr.classify_message(  # noqa: E731
                name, res["still_unclassified"], res.get("reason")
            )
        else:
            slot.info("Removing…")
            what = "Not removed"
            call = lambda: client.delete(  # noqa: E731
                "/classifications", key=entry["key"], value=entry["value"]
            )
            say = lambda _: f"Removed the saved classification for {name}."  # noqa: E731
        try:
            out = {"ok": True, "text": say(call())}
        except EngineError as e:
            out = {"ok": False, "text": f"{what}: {e}"}
        except EngineUnreachable:
            out = {"ok": False, "text": f"{what}: the engine is not answering."}
        st.session_state["cl_outcome"] = out
    (slot.success if out["ok"] else slot.error)(out["text"])
    if st.button("OK", key="cl_ok", type="primary"):
        st.session_state.pop("cl_outcome", None)
        if out["ok"]:
            finish_classify(out["text"], n)  # reruns the whole view; the modal goes
        # a failure: the form is drawn again, holding what was entered, on fresh widgets
        st.session_state["cl_draw"] = st.session_state.get("cl_draw", 0) + 1
        st.rerun(scope="fragment")


def classify_fields(entry):
    """The form inside the modal and its buttons. Returns (what was pressed: "save", "remove"
    or None, the values entered). Starts from what was entered before a failure, else from the
    saved entry, else from the defaults. Cancel closes the modal and sends nothing."""
    ent = st.session_state.get("cl_entered")
    sfx = f"{st.session_state.get('cl_draw', 0)}"  # new widgets after a failure: no stale edits
    modes, statuses = ["Proxy ticker", "Rows", fr.PRIVATE_EQUITY], ["confirmed", "estimate"]
    if ent:
        mode0 = ent["mode"]
    elif entry is None:
        mode0 = "Proxy ticker"
    else:
        mode0 = (fr.PRIVATE_EQUITY if fr.is_plain_private_equity(entry)
                 else "Rows" if not entry["proxy"] else "Proxy ticker")  # fmt: skip
    status0 = ent["status"] if ent else (entry["status"] if entry is not None else statuses[0])
    proxy0 = ent["proxy"] if ent else ((entry["proxy"] or "") if entry is not None else "")
    rows0 = ent["rows"] if ent else (list(entry["rows"] or []) if entry is not None else [])
    mode = st.radio("Classify by", modes, horizontal=True, key=f"cl_mode{sfx}",
                    index=modes.index(mode0))  # fmt: skip
    status = statuses[0]
    if mode != fr.PRIVATE_EQUITY:
        status = st.selectbox("Status", statuses, key=f"cl_status{sfx}",
                              index=statuses.index(status0))  # fmt: skip
    proxy, rows = "", []
    if mode == fr.PRIVATE_EQUITY:
        st.write("Counted whole as Private Equity. Nothing else to enter.")
    elif mode == "Proxy ticker":
        proxy = st.text_input("Public fund ticker to classify it as", key=f"cl_proxy{sfx}",
                              value=proxy0).strip()  # fmt: skip
    else:
        st.caption("Asset classes: " + ", ".join(fr.ASSET_CLASSES))
        start = [{f: r.get(f) for f in ROW_FIELDS} for r in rows0] or [
            {f: None for f in ROW_FIELDS} | {"weight": 1.0}
        ]  # fmt: skip
        rows = rows_from_editor(
            st.data_editor(
                pd.DataFrame(start, columns=ROW_FIELDS),
                num_rows="dynamic",
                hide_index=True,
                key=f"cl_rows{sfx}",
            )  # fmt: skip
        )
    save, remove, cancel = None, None, None
    cols = st.columns([1, 1, 1, 5] if entry is not None else [1, 1, 6])
    save = cols[0].button("Save", key="cl_save")
    if entry is not None:
        remove = cols[1].button("Remove", key="cl_remove")
    cancel = cols[-2].button("Cancel", key="cl_cancel")
    if cancel:
        st.session_state.pop("cl_entered", None)
        st.rerun()  # the modal goes; nothing was sent
    values = {"mode": mode, "status": status, "proxy": proxy, "rows": rows}
    return ("save" if save else "remove" if remove else None), values


main()
