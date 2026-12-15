"""FitPredict AI dashboard; predictions are always requested from Flask."""

from __future__ import annotations

import os
from pathlib import Path

import requests
import streamlit as st
from dotenv import load_dotenv
from iaces.account_ui import render_account
from iaces.api_client import APIResponseError, default_api_url, read_api_json, validate_health
from iaces.browser_history import SESSION_HEADER, new_browser_history
from iaces.dashboard import render_dashboard

st.set_page_config(page_title="FitPredict AI", page_icon=":material/monitoring:", layout="wide")

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
api_url = default_api_url()
account_mode = bool(os.getenv("IACES_ACCOUNT_DATABASE", "").strip())
session_root = os.getenv("IACES_HOSTED_SESSION_DIR", "").strip()
demo_mode = bool(session_root) and not account_mode
api_headers = {}
if demo_mode:
    if "_history_directory" not in st.session_state:
        st.session_state["_history_directory"] = new_browser_history(session_root)
    api_headers[SESSION_HEADER] = Path(st.session_state["_history_directory"].name).name

with st.container(border=True):
    intro, photo = st.columns([4, 6], vertical_alignment="center")
    with intro:
        st.title("FitPredict AI", anchor=False)
        st.write("Estimate workout calories, log meals, and track your progress.")
    photo.image(
        Path(__file__).with_name("assets") / "outdoor-training.jpg",
        width="stretch",
        alt="A runner and a road cyclist training on a quiet hillside road",
    )

with st.sidebar:
    st.subheader("Connection")
    if demo_mode:
        st.caption("Demo history belongs to this browser session. Download your progress before leaving.")
    elif not account_mode:
        api_url = st.text_input("Flask API address", value=api_url, key="iaces_api_url").strip().rstrip("/")
    if st.button("Check API", key="check_api"):
        try:
            response = requests.get(f"{api_url}/health", headers=api_headers, timeout=5)
            health = read_api_json(response)
            response.raise_for_status()
            validate_health(health)
            if health.get("model_available"):
                st.success("API is ready and the standalone calorie model is available.")
            else:
                st.warning("API is running. The standalone calorie model is unavailable.")
        except APIResponseError as exc:
            st.error(str(exc))
        except requests.RequestException as exc:
            st.error(f"Could not reach the API: {exc}")
    st.caption("Choose **Light** or **Dark** under **Theme** in the top-right menu.")

if account_mode:
    api_headers = render_account(api_url, session_root=session_root)
    if api_headers is None:
        st.stop()
elif st.session_state.get("_tracker_backend") != api_url:
    for key in tuple(st.session_state):
        if key not in {"iaces_api_url", "_history_directory", "check_api"}:
            del st.session_state[key]
    st.session_state["_tracker_backend"] = api_url

render_dashboard(api_url, api_headers)
