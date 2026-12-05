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


def contact_form(client, *, done: str | None = None) -> None:
    """Name and email, written to the engine and never read back. The form clears when saved so
    nothing typed stays on screen. `done` is the line to show after a save (None: rerun)."""
    n = st.session_state.get("contact_n", 0)  # a new key after a save empties the fields
    with st.form("sec_contact_form"):
        name = st.text_input("Name", key=f"sec_contact_name{n}")
        email = st.text_input("Email", key=f"sec_contact_email{n}")
        if st.form_submit_button("Save contact"):
            contact, problem = join_contact(name, email)
            if problem:
                st.error(problem)
                return
            _, err = _call(client, "POST", "/settings/contact", {"contact": contact})
            if err:
                st.error(err)
            else:
                st.session_state["contact_n"] = n + 1
                if done:
                    st.session_state["contact_msg"] = done
                st.rerun()


def contact_panel(client) -> None:
    """The Setup view: only this, until a SEC contact is set."""
    if err := st.session_state.pop("start_error", None):
        st.error(err)  # e.g. the settings file cannot be read, which also reads as "no contact"
    st.warning("One thing to set up: a contact for the SEC")
    st.markdown(
        "Fund look-through reads each fund's public holdings filings from the SEC. The SEC asks "
        "everyone who downloads from it to say who they are, so each request carries a contact "
        "you give here: your name and an email address.\n\n"
        "- It is sent **only to sec.gov**, and to no other site.\n"
        "- It is saved in the config file in your data folder, readable only by you.\n"
        "- Until it is set, funds are classified from their category only (no look-through). "
        "Everything else works."
    )
    contact_form(client)


def contact_settings(client) -> None:
    """The App settings view: change the contact. The saved value is never shown."""
    st.subheader("SEC contact")
    if msg := st.session_state.pop("contact_msg", None):
        st.success(msg)
    st.caption(
        "A contact is saved. Enter a new name and email to replace it; the saved one is not "
        "shown. It is sent only to sec.gov."
    )
    contact_form(client, done="Contact saved. It is used from the next run.")


def join_contact(name: str, email: str) -> tuple[str, str | None]:
    """(`Name email`, None), or ("", the sentence to show). Both are required and the email must
    have an @. The engine and the config key still see one value."""
    name, email = " ".join(name.split()), email.strip()
    if not name or not email:
        return "", "Enter both a name and an email."
    if "@" not in email or " " in email or email.startswith("@") or email.endswith("@"):
        return "", "The email must look like name@host.tld."
    return f"{name} {email}", None


KEY_PLACE = {"file": "in your data folder", "keychain": "in your computer's keychain"}


def key_panel(client, state: dict) -> None:
    have = state["openfigi_key_set"]
    st.subheader("OpenFIGI key (optional)")
    st.markdown(
        "The app works without a key. A key only matters when you hold funds or stocks "
        "outside the built-in set: looking those up is then much faster. To get one, register "
        "free at openfigi.com, copy your API key, paste it here and press Save key. It is "
        "saved on this computer only and is readable only by you. With a key, OpenFIGI can "
        "tie your lookups (which securities, never amounts) to your OpenFIGI account."
    )
    st.caption("A key is saved." if have else "No key is saved.")
    with st.form("figi_key_form", clear_on_submit=True):
        val = st.text_input("OpenFIGI key", type="password", key="figi_key_input")
        if st.form_submit_button("Save key"):
            res, err = _call(client, "POST", "/settings/openfigi-key", {"key": val})
            if err:
                st.error(err)
            else:
                st.success(f"Saved {KEY_PLACE.get(res['stored_in'], 'on this computer')}.")
    if have and st.button("Remove the saved key", key="figi_key_clear"):
        _call(client, "DELETE", "/settings/openfigi-key")
        st.rerun()


PURGE_WORD = "PURGE"


def purge_enabled(typed: str, running: bool) -> bool:
    """The button is live only when `PURGE` is typed exactly and no run is going."""
    return typed.strip() == PURGE_WORD and not running


def purge_panel(client) -> None:
    """Delete everything about the user's holdings. The engine does it; this only asks."""
    st.subheader("Purge my data")
    st.markdown(
        "**Deleted:** your accounts, the statements the app has read, positions, review items, "
        "run history, and the app's backups and reports (they hold the same data). It cannot "
        "be undone, and no backup is taken first.\n\n"
        "**Kept:** the built-in and fetched lookups, the SEC contact, the OpenFIGI key and your "
        "classifications.\n\n"
        "Your statement files stay in `statements/processed`. Move them back to `inbox` to have "
        "them read again."
    )
    running = _call(client, "GET", "/sync")[0]
    running = bool(running and running["status"] == "running")
    also = st.checkbox("Also delete my classifications", value=False, key="purge_overrides")
    typed = st.text_input(f"Type {PURGE_WORD} to confirm", key="purge_typed")
    if running:
        st.caption("A run is in progress. Purging is possible when it has finished.")
    if st.button("Purge my data", key="purge_go", disabled=not purge_enabled(typed, running)):
        res, err = _call(client, "POST", "/purge", {"overrides": also})
        if err:
            st.error(err)
        else:
            for k in ("path", "nav", "filters", "inbox_files", "last_state", "started_here"):
                st.session_state.pop(k, None)
            st.session_state["review_msg"] = (
                "Your data was purged. Statement files were not touched; move them from "
                "processed back to inbox to read them again."
            )
            st.switch_page(st.session_state["_pages"]["processing"])
