"""First run and settings: the SEC contact panel and the optional OpenFIGI key."""

from __future__ import annotations

import streamlit as st

from portfolio_xray import actions
from portfolio_xray.paths import DataPaths
from portfolio_xray.ui import queries as q


def contact_panel(paths: DataPaths) -> bool:
    """Shown until a SEC contact is set. Returns True when it is set."""
    if q.sec_contact_set(paths.root):
        return True
    st.warning("One thing to set up: a contact for the SEC")
    st.markdown(
        "Fund look-through reads each fund's public holdings filings from the SEC. The SEC asks "
        "everyone who downloads from it to say who they are, so each request carries a contact "
        "you give here: a name and an email address, like `Your Name you@example.com`.\n\n"
        "- It is sent **only to sec.gov**, and to no other site.\n"
        "- It is saved in the config file in your data folder, readable only by you.\n"
        "- Until it is set, funds are classified from their category only (no look-through). "
        "Everything else works."
    )
    with st.form("sec_contact_form"):
        val = st.text_input("Name and email", key="sec_contact_input")
        if st.form_submit_button("Save contact"):
            try:
                actions.save_sec_contact(paths, val)
            except actions.ActionError as e:
                st.error(str(e))
            else:
                st.rerun()
    return False


def key_panel(paths: DataPaths) -> None:
    from portfolio_xray.secrets import SecretStore

    have = bool(SecretStore(paths.root).openfigi_key())
    with st.expander("OpenFIGI key (optional)", expanded=False):
        st.markdown(
            "A free key from openfigi.com makes the first run faster. It ties the lookups "
            "(which securities, never amounts) to your OpenFIGI account. The app works "
            "without one."
        )
        st.caption("A key is saved." if have else "No key is saved.")
        with st.form("figi_key_form", clear_on_submit=True):
            val = st.text_input("OpenFIGI key", type="password", key="figi_key_input")
            if st.form_submit_button("Save key"):
                try:
                    where = actions.save_openfigi_key(paths, val)
                except actions.ActionError as e:
                    st.error(str(e))
                else:
                    st.success(f"Saved ({where}). It is used from the next run.")
        if have and st.button("Remove the saved key", key="figi_key_clear"):
            actions.clear_openfigi_key(paths)
            st.rerun()
