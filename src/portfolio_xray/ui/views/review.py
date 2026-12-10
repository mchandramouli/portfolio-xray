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


def account_settings(client) -> None:
    accts = client.get("/review/accounts")
    if not accts:
        st.info("No accounts yet. Import a statement first.")
    if accts:
        st.subheader("Accounts")
        st.caption(
            "The type is used to filter the portfolio (taxable, IRA, Roth, 401k, HSA). "
            "Until you set it, an account shows as Unknown type."
        )
        for a in accts:
            key = a["account_key"][:12]
            with st.form(f"acct_{key}"):
                st.markdown(f"**{a['label']}** ({a['institution']})")
                if a.get("statement_date"):
                    st.caption(
                        f"Holdings as of {a['statement_date']}. "
                        f"Imported {fr.imported_on(a['imported_at'], browser_timezone())}."
                    )
                name = st.text_input("Name", value=a["label"], key=f"an_{key}")
                types = ["(not set)", *ACCOUNT_TYPES]
                idx = types.index(a["account_type"]) if a["account_type"] in types else 0
                typ = st.selectbox("Type", types, index=idx, key=f"at_{key}")
                if st.form_submit_button("Save account"):
                    if name.strip() and name.strip() != a["label"]:
                        _do(
                            client,
                            f"/accounts/{a['account_key']}/name",
                            {"name": name},
                            ok="Saved.",
                        )
                    if typ != "(not set)" and typ != a["account_type"]:
                        _do(
                            client, f"/accounts/{a['account_key']}/type",
                            {"account_type": typ}, ok="Saved.",
                        )  # fmt: skip
            close_account(client, a)


CLOSE_LINE = (
    "A closed account leaves your totals. Its history is kept. Use this when an account was "
    "moved to another brokerage, so its holdings are not counted twice."
)


def close_account(client, a: dict) -> None:
    """A tick to confirm, then the "Mark as closed" button: the engine's own close. There is no
    reopen."""
    key = a["account_key"][:12]
    st.caption(CLOSE_LINE)
    sure = st.checkbox(f"Yes, mark {a['label']} as closed", key=f"closed_ok_{key}")
    if st.button("Mark as closed", key=f"closed_go_{key}", disabled=not sure):
        _do(client, f"/accounts/{a['account_key']}/close", {}, ok=f"{a['label']} is closed.")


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
