"""Streamlit sign-in and controls for private and guest history."""

import json
from pathlib import Path

import requests
import streamlit as st

from iaces.api_client import APIResponseError, read_api_json
from iaces.browser_history import SESSION_HEADER, new_browser_history
from iaces.config import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH


def _send(base, path, *, headers=None, method="GET", **kwargs):
    try:
        response = requests.request(method, base + path, headers=headers, timeout=10, **kwargs)
        return response.status_code, read_api_json(response)
    except (requests.RequestException, APIResponseError):
        return 503, {"error": "The account service is unavailable. Try again shortly."}


def _clear_session():
    if guest := st.session_state.get("_guest_session"):
        guest["directory"].cleanup()
    # Tracker forms, cached history, exports, and chat belong to the session that loaded them.
    for key in tuple(st.session_state):
        del st.session_state[key]


def render_account(base, *, session_root=""):
    session = st.session_state.get("_account_session")
    guest_session = st.session_state.get("_guest_session")
    active_session = session or guest_session
    if active_session and active_session["base"] != base:
        _clear_session()
        st.rerun()
    if guest_session:
        st.session_state["_account_name"] = "Guest"
        with st.sidebar:
            st.subheader("Guest session")
            st.caption("Guest history is temporary. Download any records you want to keep before leaving.")
            if st.button("Leave guest session"):
                _clear_session()
                st.rerun()
        return {SESSION_HEADER: Path(guest_session["directory"].name).name}

    if not session:
        st.subheader("Private history")
        if registered_username := st.session_state.pop("_registered_username", None):
            st.session_state["account_login_username"] = registered_username
            st.success("Account created successfully. Sign in to open your account.")
        if session_root:
            if st.button("Continue as guest"):
                directory = new_browser_history(session_root)
                _clear_session()
                st.session_state["_guest_session"] = {"directory": directory, "base": base}
                st.rerun()
            st.caption("Guests can try the tracker with temporary history.")
        action = st.segmented_control(
            "Account action", ("Sign in", "Create account"), default="Sign in",
            required=True, label_visibility="collapsed", key="account_action",
        )
        creating = action == "Create account"
        if creating:
            st.caption(
                "Choose a username of 3–40 characters. Start with a letter or digit. "
                "You can also use dots, hyphens, or underscores. "
                f"Your password must be {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters."
            )
        else:
            st.caption("Use your FitPredict username. First visit? Select **Create account** above.")

        with st.form("account_register" if creating else "account_login", clear_on_submit=True):
            username = st.text_input(
                "Username", max_chars=40, autocomplete="username",
                key="account_register_username" if creating else "account_login_username",
            )
            password = st.text_input(
                "Password", type="password", max_chars=MAX_PASSWORD_LENGTH,
                autocomplete="new-password" if creating else "current-password",
            )
            submit = st.form_submit_button(action, type="primary")
        if submit:
            path = "/account/register" if creating else "/account/login"
            _, result = _send(base, path, method="POST", json={"username": username, "password": password})
            if result.get("success"):
                _clear_session()
                if creating:
                    st.session_state["_registered_username"] = result["username"]
                else:
                    st.session_state["_account_session"] = {"token": result["token"], "base": base}
                st.rerun()
            st.error(result.get("error", f"{action} failed. Try again."))
        return None

    headers = {"Authorization": f"Bearer {session['token']}"}
    status, result = _send(base, "/account", headers=headers)
    if status == 401:
        _clear_session()
        st.rerun()
    if not result.get("success"):
        st.error(result.get("error", "Could not open your account."))
        return None

    st.session_state["_account_name"] = result["username"]
    with st.sidebar:
        st.subheader("Account")
        st.text(result["username"])
        if st.button("Sign out"):
            status, reply = _send(base, "/account/logout", headers=headers, method="POST")
            if reply.get("success") or status == 401:
                _clear_session()
                st.rerun()
            st.error(reply.get("error", "Could not sign out."))
        with st.expander("Export and delete account"):
            if st.button("Prepare history export"):
                st.session_state.pop("_account_export", None)
                _, reply = _send(base, "/account/export", headers=headers)
                if reply.get("success"):
                    st.session_state["_account_export"] = json.dumps(reply, indent=2, ensure_ascii=False)
                else:
                    st.error(reply.get("error", "Could not export history."))
            if export := st.session_state.get("_account_export"):
                st.download_button("Download history", export, file_name="fitpredict-history.json",
                                   mime="application/json", on_click="ignore")
            with st.form("account_delete", clear_on_submit=True):
                password = st.text_input("Confirm password", type="password", max_chars=MAX_PASSWORD_LENGTH)
                confirmed = st.checkbox("Delete my account and saved history")
                delete = st.form_submit_button("Delete account")
            if delete and confirmed:
                _, reply = _send(base, "/account", headers=headers, method="DELETE", json={"password": password})
                if reply.get("success"):
                    _clear_session()
                    st.rerun()
                st.error(reply.get("error", "Could not delete the account."))
            elif delete:
                st.error("Confirm that you want to delete your account and history.")
    return headers
