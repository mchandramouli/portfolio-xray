"""First run and settings: the SEC contact panel and the optional OpenFIGI key. Everything is
the engine's API; the contact and the key are written and never read back."""

from __future__ import annotations

import streamlit as st

from portfolio_xray.engine.client import EngineError, EngineUnreachable


def _call(client, method: str, path: str, body: dict | None = None):
    """(result, error sentence). The engine's own sentences are shown as they are."""
    try:
        return client.request(method, path, json=body), None
    except EngineError as e:
        return None, str(e)
    except EngineUnreachable:
        return None, "The engine is not answering. Try again in a moment."


def contact_panel(client, state: dict) -> bool:
    """Shown until a SEC contact is set. Returns True when it is set."""
    if state["contact_set"]:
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
            _, err = _call(client, "POST", "/settings/contact", {"contact": val})
            if err:
                st.error(err)
            else:
                st.rerun()
    return False


def key_panel(client, state: dict) -> None:
    have = state["openfigi_key_set"]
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
                res, err = _call(client, "POST", "/settings/openfigi-key", {"key": val})
                if err:
                    st.error(err)
                else:
                    st.success(f"Saved ({res['stored_in']}). It is used from the next run.")
        if have and st.button("Remove the saved key", key="figi_key_clear"):
            _call(client, "DELETE", "/settings/openfigi-key")
            st.rerun()
