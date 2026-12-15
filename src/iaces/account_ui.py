"""Streamlit sign-in and controls for private history."""

import json

import requests
import streamlit as st

from iaces.api_client import APIResponseError, read_api_json


def _send(base, path, *, headers=None, method="GET", **kwargs):
    try:
        response = requests.request(method, base + path, headers=headers, timeout=10, **kwargs)
        return response.status_code, read_api_json(response)
    except (requests.RequestException, APIResponseError):
        return 503, {"error": "The account service is unavailable. Try again shortly."}


def _clear_session():
    # Tracker forms, cached history, exports, and chat belong to the account that loaded them.
    for key in tuple(st.session_state):
        del st.session_state[key]


def render_account(base):
    session = st.session_state.get("_account_session")
    if session and session["base"] != base:
        _clear_session()
        st.rerun()
    if not session:
        with st.form("account_login", clear_on_submit=True):
            st.subheader("Private history")
            username = st.text_input("Username", max_chars=40)
            password = st.text_input("Password", type="password", max_chars=128)
            left, right = st.columns(2)
            sign_in = left.form_submit_button("Sign in", type="primary")
            register = right.form_submit_button("Create account")
        if sign_in or register:
            path = "/account/register" if register else "/account/login"
            _, result = _send(base, path, method="POST", json={"username": username, "password": password})
            if result.get("success"):
                _clear_session()
                st.session_state["_account_session"] = {"token": result["token"], "base": base}
                st.rerun()
            st.error(result.get("error", "Sign-in failed."))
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
                password = st.text_input("Confirm password", type="password", max_chars=128)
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
