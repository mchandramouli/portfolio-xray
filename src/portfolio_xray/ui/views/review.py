"""Things the user decides: name an account, set its type, confirm or discard a held
statement, dismiss an item. Everything here is a call to the engine's API."""

from __future__ import annotations

import streamlit as st

from portfolio_xray.engine.client import EngineError, EngineUnreachable
from portfolio_xray.ui import frames as fr

ACCOUNT_TYPES = ("taxable", "IRA", "Roth", "401k", "HSA")  # what the engine accepts

PLAIN = {
    "failed_file": "A file could not be read",
    "row_no_value": "A row has no value",
    "non_ordinary_row": "A row is not an ordinary holding (kept at its reported value)",
    "non_usd": "A holding is not in US dollars (left out of the totals)",
    "duplicate_account": "Two accounts may be the same account",
    "drop_guard": "A statement is much smaller than the one before it",
    "agent_proposal": "A proposal",
}


def browser_timezone() -> str | None:
    """The browser's timezone name, or None when it gives none."""
    try:
        return st.context.timezone or None
    except Exception:  # an old browser, or a test with no browser: the UTC date is shown
        return None


def show_message() -> None:
    """The line the last action left, shown once on the page that follows it."""
    if msg := st.session_state.pop("review_msg", None):
        st.success(msg)


def _do(client, path: str, body: dict | None = None, *, ok: str) -> None:
    try:
        client.post(path, body)
    except EngineError as e:
        st.error(str(e))
    except EngineUnreachable:
        st.error("The engine is not answering. Try again in a moment.")
    else:
        st.session_state["review_msg"] = ok
        st.rerun()


def files_needing_name(client) -> None:
    waiting = client.get("/review/files")
    if waiting:
        st.subheader("Files that need an account name")
        st.caption("These files have no account number. Name the account; the next run imports it.")
        for f in waiting:
            with st.form(f"name_file_{f['file_hash'][:12]}"):
                st.markdown(
                    f"**{f['filename']}**" + (f" (named {f['given']})" if f["given"] else "")
                )
                name = st.text_input("Account name", key=f"fname_{f['file_hash'][:12]}")
                if st.form_submit_button("Save name"):
                    _do(
                        client, f"/files/{f['file_hash']}/name", {"name": name},
                        ok="Saved. Press Start importing to import the file.",
                    )  # fmt: skip


def accounts_without_type(client) -> int:
    """How many open accounts have no type yet."""
    return sum(1 for a in client.get("/review/accounts") if not a["account_type"])


ROW = [3, 2, 2, 3, 2, 1, 2]  # Name, Holdings as of, Imported, friendly name, type, Saved, Close
SAVED_CSS = (
    "<style>@keyframes acct-fade{0%,65%{opacity:1;visibility:visible}"
    "99%{opacity:0;visibility:visible}100%{opacity:0;visibility:hidden}}"
    ".acct-saved{color:var(--st-green-color,#1a7f37);font-size:.9rem;opacity:1;"
    "animation:acct-fade 3s linear forwards}</style>"
)


def _row_key(a: dict) -> str:
    return a["account_key"][:12]


def _save(client, key: str, path: str, body: dict, a_key: str, resync: bool) -> None:
    """One save from a widget's `on_change`: one call to the engine, and what the row shows next.
    A success leaves "Saved" for the next draw of this row only; a failure leaves the sentence
    until the row's next save. After a failure the row's widgets are drawn again on new keys, so
    they show the stored value."""
    errs = st.session_state.setdefault("acct_err", {})
    errs.pop(key, None)
    try:
        client.post(f"/accounts/{a_key}/{path}", body)
    except EngineError as e:
        errs[key] = f"Not saved: {e}"
    except EngineUnreachable:
        errs[key] = "Not saved: the engine is not answering."
    else:
        st.session_state["acct_saved"] = key
        if not resync:
            return
    st.session_state[f"acct_n_{key}"] = st.session_state.get(f"acct_n_{key}", 0) + 1


def _name_changed(client, a: dict) -> None:
    key = _row_key(a)
    n = st.session_state.get(f"acct_n_{key}", 0)
    raw = st.session_state.get(f"acct_name_{key}_{n}") or ""
    value = " ".join(raw.split())
    if value == (st.session_state.get(f"acct_was_{key}") or ("",))[0]:
        if raw != value:  # only spacing differs: show the stored value again, send nothing
            st.session_state[f"acct_n_{key}"] = n + 1
        return
    _save(client, key, "name", {"name": value}, a["account_key"], resync=raw != value)


def _type_changed(client, a: dict) -> None:
    key = _row_key(a)
    n = st.session_state.get(f"acct_n_{key}", 0)
    value = st.session_state.get(f"acct_type_{key}_{n}")
    if value is None or value == (st.session_state.get(f"acct_was_{key}") or ("", None))[1]:
        st.session_state[f"acct_n_{key}"] = n + 1  # a type cannot be set back to none
        return
    _save(client, key, "type", {"account_type": value}, a["account_key"], resync=False)


def account_settings(client) -> None:
    """One row per open account: its fixed label, the two dates, a text box for a friendly name,
    a dropdown for the type and Close account. Nothing has a Save button: the text box saves on
    Enter or when it is left, the dropdown when a type is picked (`on_change`), each as one call
    to the engine."""
    st.session_state.pop("acct_close_out", None)  # an outcome left by an earlier session is stale
    accts = client.get("/review/accounts")
    if not accts:
        st.info("No accounts yet. Import a statement first.")
        return
    st.subheader("Accounts")
    st.caption(
        "A friendly name is shown in place of the account's name everywhere. The type is used to "
        "filter the portfolio (taxable, IRA, Roth, 401k, HSA). Until you set it, an account shows "
        "as Unknown type."
    )
    st.html(SAVED_CSS)
    head = st.columns(ROW, vertical_alignment="center")
    for col, text in zip(head, ("Name", "Holdings as of", "Imported", "Friendly name", "Type"),
                         strict=False):  # fmt: skip
        col.markdown(f"**{text}**")
    just_saved = st.session_state.pop("acct_saved", None)
    tz = browser_timezone()
    for a in accts:
        key = _row_key(a)
        n = st.session_state.get(f"acct_n_{key}", 0)
        st.session_state[f"acct_was_{key}"] = (a["friendly_name"] or "", a["account_type"])
        with st.container(key=f"acct_row_{key}"):
            cols = st.columns(ROW, vertical_alignment="center")
            cols[0].markdown(f"**{a['label']}**")
            cols[1].markdown(a["statement_date"] or "–")
            cols[2].markdown(fr.imported_on(a["imported_at"], tz) if a["imported_at"] else "–")
            cols[3].text_input(
                "Friendly name", value=a["friendly_name"] or "", key=f"acct_name_{key}_{n}",
                label_visibility="collapsed", placeholder=a["label"],
                on_change=_name_changed, args=(client, a),
            )  # fmt: skip
            types = list(ACCOUNT_TYPES)
            cols[4].selectbox(
                "Type", types, key=f"acct_type_{key}_{n}", label_visibility="collapsed",
                index=types.index(a["account_type"]) if a["account_type"] in types else None,
                placeholder="Not set", on_change=_type_changed, args=(client, a),
            )  # fmt: skip
            if just_saved == key:
                cols[5].html("<span class='acct-saved'>Saved</span>")
            if cols[6].button("Close account", key=f"acct_close_{key}"):
                st.dialog(a["friendly_name"] or a["label"], dismissible=False)(close_dialog)(
                    client, a
                )  # fmt: skip
            if err := st.session_state.get("acct_err", {}).get(key):
                st.error(err)


CLOSE_LINE = (
    "A closed account leaves your totals. Its history is kept. Use this when an account was "
    "moved to another brokerage, so its holdings are not counted twice."
)


def close_dialog(client, a: dict) -> None:
    """The modal for Close account: the sentence, then OK and Cancel. OK is one call to the
    engine; after a success the whole page is drawn again without the row, after a failure the
    modal shows the engine's sentence with an OK that closes it. There is no reopen."""
    slot = st.empty()  # the question, or the failure in its place: never both
    out = st.session_state.get("acct_close_out")
    if out is None:
        with slot.container():
            st.markdown(CLOSE_LINE)
            ok, cancel = st.columns(2)
            cancelled = cancel.button("Cancel", key="acct_close_cancel")
            confirmed = ok.button("OK", key="acct_close_ok", type="primary")
        if cancelled:
            st.rerun()  # the modal goes; nothing was sent
        if not confirmed:
            return
        try:
            client.post(f"/accounts/{a['account_key']}/close", {})
        except EngineError as e:
            out = f"Not closed: {e}"
        except EngineUnreachable:
            out = "Not closed: the engine is not answering."
        else:
            st.session_state["review_msg"] = f"{a['friendly_name'] or a['label']} is closed."
            st.rerun()
        st.session_state["acct_close_out"] = out
    with slot.container():
        st.error(out)
        if st.button("OK", key="acct_close_fail_ok", type="primary"):
            st.session_state.pop("acct_close_out", None)
            st.rerun()


def held_statements(client) -> None:
    """The held statements' buttons: confirm that the drop is real, or discard the statement.
    Drawn inside the import status panel."""
    for it in client.get("/review/items"):
        if it["kind"] != "drop_guard":
            continue
        ref = it["ref"]
        st.markdown(f"**{PLAIN['drop_guard']}**")
        st.caption(str(ref.get("reason", "")))
        c1 = st.button("Confirm: the drop is real", key=f"cf_{it['item_id']}")
        c2 = st.button("Discard this statement", key=f"ds_{it['item_id']}")
        if c1:
            _do(client, f"/snapshots/{int(ref['snapshot'])}/confirm", ok="Confirmed.")
        if c2:
            _do(client, f"/snapshots/{int(ref['snapshot'])}/discard", ok="Discarded.")


def needs_review(client) -> None:
    """Every other open item. Held statements are in the import status panel."""
    items = [it for it in client.get("/review/items") if it["kind"] != "drop_guard"]
    if items:
        st.subheader("Needs review")
        for it in items:
            ref = it["ref"]
            st.markdown(f"**{PLAIN.get(it['kind'], it['kind'])}**")
            detail = ref.get("name") or ref.get("reason") or ref.get("file") or ""
            if detail:
                st.caption(str(detail))
            if st.button("Dismiss", key=f"dm_{it['item_id']}"):
                _do(client, f"/review/items/{it['item_id']}/dismiss", ok="Dismissed.")
