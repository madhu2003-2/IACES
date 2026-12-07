"""FitPredict AI dashboard; predictions are always requested from Flask."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import requests
import streamlit as st
from iaces.api_client import APIResponseError, default_api_url, read_api_json, validate_health

st.set_page_config(page_title="FitPredict AI", page_icon="🏃", layout="wide")

api_url = default_api_url()
hosted_sessions = os.getenv("IACES_HOSTED_SESSION_DIR")
api_headers = {}
if hosted_sessions:
    if "_history_directory" not in st.session_state:
        st.session_state["_history_directory"] = TemporaryDirectory(prefix="session-", dir=hosted_sessions)
    api_headers["X-IACES-Session"] = Path(st.session_state["_history_directory"].name).name
st.title("FitPredict AI")
st.caption("Workout calorie estimates powered by your trained model.")

with st.sidebar:
    st.subheader("Connection")
    if hosted_sessions:
        st.caption("Demo history belongs to this browser session. Download your progress before leaving.")
    else:
        api_url = st.text_input("Flask API address", value=api_url, key="iaces_api_url").strip().rstrip("/")
    if st.button("Check API", key="check_api"):
        try:
            response = requests.get(f"{api_url}/health", headers=api_headers, timeout=5)
            health = read_api_json(response)
            response.raise_for_status()
            validate_health(health)
            if health.get("model_available"):
                st.success("API is ready and a model is available.")
            else:
                st.warning("API is running. Train the model before predicting.")
        except APIResponseError as exc:
            st.error(str(exc))
        except requests.RequestException as exc:
            st.error(f"Could not reach the API: {exc}")

from iaces.dashboard import render_dashboard

render_dashboard(api_url, api_headers)
