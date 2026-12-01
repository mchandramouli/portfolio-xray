"""Things the user decides: name an account, set its type, confirm or discard a held
statement, dismiss an item. Everything here goes through `actions`."""

from __future__ import annotations

import json

import streamlit as st

from portfolio_xray import actions
from portfolio_xray.accounts import ACCOUNT_TYPES
from portfolio_xray.paths import DataPaths
from portfolio_xray.ui import queries as q

PLAIN = {
    "failed_file": "A file could not be read",
    "row_no_value": "A row has no value",
    "non_ordinary_row": "A row is not an ordinary holding (kept at its reported value)",
    "non_usd": "A holding is not in US dollars (left out of the totals)",
    "duplicate_account": "Two accounts may be the same account",
    "drop_guard": "A statement is much smaller than the one before it",
    "agent_proposal": "A proposal",
}


def _do(fn, *args, ok: str) -> None:
    try:
        fn(*args)
    except actions.ActionError as e:
        st.error(str(e))
    else:
        st.session_state["review_msg"] = ok
        st.rerun()


def render(paths: DataPaths, conn) -> None:
    waiting = q.files_needing_a_name(conn)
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
                        actions.name_waiting_file, paths, f["file_hash"], name,
                        ok="Saved. Press Start Processing to import the file.",
                    )  # fmt: skip

    accts = q.accounts_for_editing(conn)
    if accts:
        st.subheader("Accounts")
        for a in accts:
            key = a["account_key"][:12]
            with st.form(f"acct_{key}"):
                st.markdown(f"**{a['label']}** ({a['institution']})")
                name = st.text_input("Name", value=a["label"], key=f"an_{key}")
                types = ["(not set)", *ACCOUNT_TYPES]
                idx = types.index(a["account_type"]) if a["account_type"] in types else 0
                typ = st.selectbox("Type", types, index=idx, key=f"at_{key}")
                if st.form_submit_button("Save account"):
                    if name.strip() and name.strip() != a["label"]:
                        _do(actions.name_account, paths, a["account_key"], name, ok="Saved.")
                    if typ != "(not set)" and typ != a["account_type"]:
                        _do(actions.set_account_type, paths, a["account_key"], typ, ok="Saved.")

    items = q.open_review_items(conn)
    if items:
        st.subheader("Needs review")
        for it in items:
            ref = json.loads(it["ref"])
            st.markdown(f"**{PLAIN.get(it['kind'], it['kind'])}**")
            if it["kind"] == "drop_guard":
                st.caption(str(ref.get("reason", "")))
                c1 = st.button("Confirm: the drop is real", key=f"cf_{it['item_id']}")
                c2 = st.button("Discard this statement", key=f"ds_{it['item_id']}")
                if c1:
                    _do(actions.confirm_held, paths, int(ref["snapshot"]), ok="Confirmed.")
                if c2:
                    _do(actions.discard_held, paths, int(ref["snapshot"]), ok="Discarded.")
            else:
                detail = ref.get("name") or ref.get("reason") or ref.get("file") or ""
                if detail:
                    st.caption(str(detail))
                if st.button("Dismiss", key=f"dm_{it['item_id']}"):
                    _do(actions.dismiss_item, paths, int(it["item_id"]), ok="Dismissed.")
