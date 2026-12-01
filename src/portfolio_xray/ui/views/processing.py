"""The processing view: files waiting, Start Processing, a bar per file, an activity zone, and
what changed when the run ends.

Reads the database and the inbox listing. Never fetches and never processes: the button starts
`background.start_processing`, which launches a separate process. Layout is vertical only (no
columns, no tables) so it cannot disturb the drill-down below it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import streamlit as st

from portfolio_xray.paths import DataPaths
from portfolio_xray.progress import eta_text, friendly
from portfolio_xray.ui import queries as q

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


def stage_line(run) -> str | None:
    if not run["stage"] or not run["stage_total"]:
        return None
    done, total = run["stage_done"] or 0, run["stage_total"]
    text = f"{friendly(run['stage'], total)}: {done:,} of {total:,}"
    if run["eta_seconds"] is not None:
        text += f" ({eta_text(run['eta_seconds'])})"
    return text


def read_state(conn) -> ProcessingState:
    """Everything the panel shows, from the newest run only."""
    run = q.latest_run(conn)
    if run is None:
        return ProcessingState(False, None, "idle")
    rid, status = int(run["run_id"]), run["status"]
    files = q.run_files(conn, rid)
    report = json.loads(run["report"]) if run["report"] else None
    bars = [_bar(f) for f in files]
    if status == "running":
        return ProcessingState(
            True, rid, "running" if files else "starting", bars, q.run_activity(conn, rid),
            stage_line(run),
        )  # fmt: skip
    reason = None
    if status in ("failed", "interrupted"):
        reason = (report or {}).get("reason") or (
            "The sync was stopped before it finished. The unfinished files are waiting; "
            "press Start Processing to continue."
            if status == "interrupted"
            else "The sync stopped because of an error. Press Start Processing to try again."
        )
    summary = report if status == "done" and report and "files" in report else None
    return ProcessingState(False, rid, status, bars, [], None, reason, summary)


def _money(cents: int) -> str:
    return q.fmt_money(int(cents))


def render_summary(s: dict) -> None:
    st.markdown("**What changed**")
    for f in s["files"]:
        extra = f": {f['detail']}" if f["detail"] and f["status"] != "done" else ""
        st.markdown(f"- {f['name']}: {f['status']}{extra}")
    for a in s["accounts"]:
        chg = "" if a["change_cents"] is None else f", change {_money(a['change_cents'])}"
        st.markdown(
            f"- {a['account']}: {a['positions']} positions, {_money(a['total_cents'])} "
            f"as of {a['statement_date']}{chg}"
        )
    n = s["new_securities"]["count"]
    st.markdown(f"- {n} new securit{'y' if n == 1 else 'ies'}")
    if s["open_review_items"]:
        kinds = ", ".join(
            f"{v} {k.replace('_', ' ')}" for k, v in sorted(s["new_review_items"].items())
        )
        st.warning(
            f"{s['open_review_items']} item(s) need review" + (f" (new: {kinds})" if kinds else "")
        )


def render_state(state: ProcessingState) -> None:
    if state.state == "starting":
        st.info("Starting...")
    for b in state.bars:
        st.progress(b.fraction, text=f"{b.name}: {b.status_text}")
    if state.running:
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
    if state.summary:
        render_summary(state.summary)


def waiting_files(paths: DataPaths, refresh: bool = False):
    """The inbox listing, read when the page loads or the user refreshes it."""
    from portfolio_xray.sync import scan_inbox

    if refresh or "inbox_files" not in st.session_state:
        st.session_state["inbox_files"] = scan_inbox(paths)
    return st.session_state["inbox_files"]


def start(paths: DataPaths) -> None:
    from portfolio_xray.background import start_processing

    try:
        res = start_processing(paths)
    except Exception:
        st.session_state["start_error"] = (
            "Could not start the sync. Check the data folder is writable."
        )
        return
    if not res.started:
        st.session_state["start_note"] = "A sync is already running."
    st.session_state.pop("inbox_files", None)


def _recover(paths: DataPaths) -> None:
    """Clear the lock a dead run left, so a stopped sync does not look alive."""
    from portfolio_xray.background import recover_stale_runs
    from portfolio_xray.db.repo import Repo

    repo = Repo.open(paths.db)
    try:
        recover_stale_runs(repo, paths)
    finally:
        repo.close()


def render(paths: DataPaths, run_every: int | None = REFRESH_SECONDS) -> None:
    st.subheader("Processing")
    if err := st.session_state.pop("start_error", None):
        st.error(err)
    if note := st.session_state.pop("start_note", None):
        st.info(note)

    @st.fragment(run_every=run_every)
    def panel() -> None:
        _recover(paths)
        conn = q.connect_readonly(paths.db)
        try:
            state = read_state(conn)
        finally:
            conn.close()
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
            files = waiting_files(paths)
            if files:
                st.markdown(f"**{len(files)} file(s) waiting in the inbox**")
                for f in files:
                    kind = f.source_id or "format not recognised"
                    st.markdown(f"- {f.name}: {kind}, {_size(f.size)}")
            else:
                st.markdown(f"No files waiting. Put statements in `{paths.inbox}`.")
            if st.button("Refresh list", key="refresh_list"):
                waiting_files(paths, refresh=True)
                st.rerun(scope="fragment")
        if st.button(
            "Start Processing", key="start_processing", disabled=state.running, type="primary"
        ):
            start(paths)
            st.rerun(scope="app")
        render_state(state)

    panel()
