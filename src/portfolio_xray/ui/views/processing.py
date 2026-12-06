"""The import view: files waiting, Start importing, a bar per file, an activity zone, what
changed when the run ends (inside one closed expander), and the import status panel.

Reads the engine's `GET /sync` and `GET /inbox`. Never fetches and never processes: the button
starts the engine's `POST /sync`. Layout is vertical only (no
columns, no tables) so it cannot disturb the drill-down below it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import streamlit as st

from portfolio_xray.ui import frames as fr

REFRESH_SECONDS = 2
STEP_LABELS = {
    "reading": "Reading",
    "classifying": "Classifying",
    "looking up funds": "Looking up funds",
}
STATUS_LABELS = {
    "waiting": "Waiting",
    "done": "Done",
    "held": "Held for review",
    "failed": "Failed",
}


@dataclass
class FileBar:
    name: str
    status_text: str
    fraction: float


@dataclass
class ProcessingState:
    running: bool
    run_id: int | None
    state: str  # idle | starting | running | done | failed | interrupted
    bars: list[FileBar] = field(default_factory=list)
    activity: list[str] = field(default_factory=list)
    stage_line: str | None = None
    reason: str | None = None
    summary: dict | None = None


def _bar(f) -> FileBar:
    total, done = f["total"] or 0, f["done"] or 0
    status = f["status"]
    if status == "working":
        label = STEP_LABELS.get(f["step"] or "", "Working")
        text = f"{label}: {done} of {total}" if total else label
        frac = done / total if total else 0.0
    elif status == "done":
        text, frac = STATUS_LABELS["done"], 1.0
    elif status == "held":
        text = STATUS_LABELS["held"] + (f": {f['detail']}" if f["detail"] else "")
        frac = 1.0 if total and done >= total else (done / total if total else 0.0)
    elif status == "failed":
        text = STATUS_LABELS["failed"] + (f": {f['detail']}" if f["detail"] else "")
        frac = 0.0
    else:
        text = STATUS_LABELS["waiting"] + (f" ({f['detail']})" if f["detail"] else "")
        frac = 0.0
    kind = f"{f['source_id']}, " if f["source_id"] else ""
    return FileBar(f"{f['name']} ({kind}{_size(f['size_bytes'])})", text, min(max(frac, 0.0), 1.0))


def _size(n: int | None) -> str:
    n = n or 0
    return f"{n / 1024:,.0f} KB" if n >= 1024 else f"{n} B"


def read_state(snap: dict) -> ProcessingState:
    """Everything the panel shows, from the engine's answer to `GET /sync`."""
    status = snap["status"]
    if status == "idle":
        return ProcessingState(False, None, "idle")
    bars = [_bar(f) for f in snap["files"]]
    stage = snap.get("stage")
    stage_text = None
    if stage:
        stage_text = f"{stage['text']}: {stage['done']:,} of {stage['total']:,}"
        if stage.get("eta_text"):
            stage_text += f" ({stage['eta_text']})"
    if status == "running":
        return ProcessingState(
            True, snap["run_id"], "running" if bars else "starting", bars,
            snap["activity"][-6:], stage_text,
        )  # fmt: skip
    return ProcessingState(
        False, snap["run_id"], status, bars, [], None, snap.get("reason"), snap.get("summary")
    )


def plural(n: int, one: str, many: str | None = None) -> str:
    """ "1 position", "2 positions", "0 positions"; `many` for an irregular plural."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _money(cents: int) -> str:
    return fr.fmt_money(int(cents))


def render_summary(s: dict) -> None:
    st.markdown("**What changed**")
    for f in s["files"]:
        shown = f["detail"] and (f["status"] != "done" or "was not imported" in f["detail"])
        extra = f": {f['detail']}" if shown else ""  # "already imported" stays out
        st.markdown(f"- {f['name']}: {f['status']}{extra}")
    for a in s["accounts"]:
        chg = "" if a["change_cents"] is None else f", change {_money(a['change_cents'])}"
        st.markdown(
            f"- {a['account']}: {plural(a['positions'], 'position')}, {_money(a['total_cents'])} "
            f"as of {a['statement_date']}{chg}"
        )
    n = s["new_securities"]["count"]
    st.markdown(f"- {plural(n, 'new security', 'new securities')}")
    if line := (s.get("refresh_failures") or {}).get("line"):
        st.info(line)
    if s["open_review_items"]:
        kinds = ", ".join(
            f"{v:,} {k.replace('_', ' ')}" for k, v in sorted(s["new_review_items"].items())
        )
        st.warning(
            f"{plural(s['open_review_items'], 'item')} "
            f"{'needs' if s['open_review_items'] == 1 else 'need'} review"
            + (f" (new: {kinds})" if kinds else "")
        )


def render_state(state: ProcessingState) -> None:
    """During a run the bars and the activity zone show as they are. After a run the bars and
    "What changed" go inside one closed expander, "Last import: details"."""
    if state.state == "starting":
        st.info("Starting...")
    if state.running:
        _bars(state)
        with st.container(border=True, key="activity_zone"):
            st.caption("What the app is doing now")
            if state.stage_line:
                st.markdown(f"**{state.stage_line}**")
            for line in state.activity:
                st.text(line)
            if not state.activity and not state.stage_line:
                st.text("Starting...")
    if state.reason:
        st.error(state.reason)
    if not state.running and (state.bars or state.summary):
        with st.expander("Last import: details", expanded=False):
            _bars(state)
            if state.summary:
                render_summary(state.summary)


def _bars(state: ProcessingState) -> None:
    if state.bars:  # the bars are that run's; say so, the inbox may be empty again
        st.caption("This run" if state.running else "Last run")
    for b in state.bars:
        st.progress(b.fraction, text=f"{b.name}: {b.status_text}")


def waiting_files(client, refresh: bool = False):
    """The inbox listing, read when the page loads or the user refreshes it."""
    if refresh or "inbox_files" not in st.session_state:
        st.session_state["inbox_files"] = client.get("/inbox")
    return st.session_state["inbox_files"]


def start(client) -> None:
    from portfolio_xray.engine.client import EngineError, EngineUnreachable

    try:
        res = client.post("/sync")
    except EngineError as e:
        st.session_state["start_error"] = f"Could not start the import. {e}"
        return
    except EngineUnreachable:
        st.session_state["start_error"] = "Could not start the import: the engine is not answering."
        return
    st.session_state["started_here"] = True  # this session's run: show "What changed" after it
    if not res["started"]:
        st.session_state["start_note"] = "An import is already running."
    st.session_state.pop("inbox_files", None)


def _goto(view: str, tab: str | None = None) -> None:
    st.session_state["started_here"] = False
    st.session_state["goto"] = view
    if tab:
        st.session_state["open_tab"] = tab
    st.rerun(scope="app")


def status_facts(client) -> dict:
    """What the import status panel says, all read from the engine: held statements, open
    accounts and how many have no type, the Unclassified dollars and the portfolio's dollars,
    and the holdings and accounts that are current."""
    counts = client.state()["counts"]
    accounts = client.get("/review/accounts")
    unclassified = sum(r["value_cents"] for r in client.get("/coverage/unclassified"))
    total = sum(r["value_cents"] for r in client.get("/coverage/accounts"))
    return {
        "held": client.get("/review/counts")["held_snapshots"],
        "accounts": len(accounts),
        "untyped": sum(1 for a in accounts if not a["account_type"]),
        "unclassified_cents": int(unclassified),
        "total_cents": int(total),
        "holdings": counts["current_positions"],
        "current_accounts": counts["current_snapshots"],
    }


def status_panel(client, has_data: bool) -> None:
    """The import status panel, shown when no run is in progress: what needs doing, each part
    only when it applies, and "Go to Portfolio" always. The first navigation button shown is the
    highlighted one (the confirm and discard buttons of a held statement never are: they
    decide something, and a highlight would nudge)."""
    from portfolio_xray.ui.views import review

    f = status_facts(client)
    if not has_data and not f["held"]:
        return
    pct = fr.pct(f["unclassified_cents"], f["total_cents"])
    parts = [f["held"] > 0, f["untyped"] > 0, f["unclassified_cents"] > 0]
    primary = ["primary"]  # the first navigation button drawn takes it

    def nav(label: str, key: str, view: str, tab: str | None = None) -> None:
        kind = primary.pop() if primary else "secondary"
        if st.button(label, key=key, type=kind):
            _goto(view, tab)

    with st.container(border=True, key="import_status"):
        st.markdown("**Import status**")
        if parts[0]:
            st.markdown(
                f"**{plural(f['held'], 'statement')} held for review.** A held statement is left "
                "out of your totals until you confirm it."
            )
            review.held_statements(client)
        if parts[1]:
            st.markdown(f"**{f['untyped']:,} of {f['accounts']:,} accounts have no type.**")
            st.caption(
                "Setting a type lets you view accounts together, for example IRA, Roth and 401k "
                "for all retirement money, or taxable alone."
            )
            nav("Set account types", "go_account_settings", "account_settings")
        if parts[2]:
            st.markdown(
                f"**{pct} of your portfolio ({_money(f['unclassified_cents'])}) is Unclassified.**"
            )
            st.caption("Classifying these holdings makes every view more accurate.")
            nav("Classify holdings", "go_classify", "portfolio", "Classify")
        if parts[1] or parts[2]:
            st.caption("You can do both later, in Account settings and on the Classify tab.")
        if not any(parts):
            st.markdown(
                f"{plural(f['holdings'], 'holding')} in "
                f"{plural(f['current_accounts'], 'account')} "
                f"{'is' if f['holdings'] == 1 else 'are'} imported. Nothing needs your attention."
            )
        if has_data:
            nav("Go to Portfolio", "go_portfolio", "portfolio")


def render(
    client, inbox_label: str, run_every: int | None = REFRESH_SECONDS, has_data: bool = False
) -> None:
    st.subheader("Import")
    if err := st.session_state.pop("start_error", None):
        st.error(err)
    if note := st.session_state.pop("start_note", None):
        st.info(note)

    @st.fragment(run_every=run_every)
    def panel() -> None:
        try:
            state = read_state(client.get("/sync"))
        except Exception:
            st.session_state["engine_down"] = True
            st.warning("The engine is not answering. Trying again...")
            return
        if st.session_state.pop("engine_down", False):
            st.rerun(scope="app")  # it is back: draw the whole page again
        prev = st.session_state.get("last_state")
        st.session_state["last_state"] = (state.run_id, state.state)
        if (
            prev
            and prev[0] == state.run_id
            and prev[1] in ("running", "starting")
            and not state.running
        ):
            st.rerun(scope="app")  # the run ended: refresh every view below
        if not state.running:
            files = waiting_files(client)
            if files:
                st.markdown(f"**{plural(len(files), 'file')} waiting in the inbox**")
                for f in files:
                    kind = f["source_id"] or "format not recognised"
                    st.markdown(f"- {f['name']}: {kind}, {_size(f['size_bytes'])}")
            else:
                st.markdown(f"No files waiting. Put statements in `{inbox_label}`.")
            if st.button("Refresh list", key="refresh_list"):
                waiting_files(client, refresh=True)
                st.rerun(scope="fragment")
        if st.button(
            "Start importing", key="start_processing", disabled=state.running, type="primary"
        ):
            start(client)
            st.rerun(scope="app")
        if state.summary and not st.session_state.get("started_here"):
            state.summary = None  # a returning user sees no old "What changed"
        render_state(state)
        if not state.running:
            status_panel(client, has_data)

    panel()
