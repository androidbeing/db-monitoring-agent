"""DB Sentinel dashboard. Run with `streamlit run dashboard/app.py`.

Signs in through the API's token endpoint and forwards the JWT on every call.
"""

from __future__ import annotations

import streamlit as st

from dashboard.client import ApiClient

st.set_page_config(page_title="DB Sentinel", layout="wide")


def client() -> ApiClient:
    return ApiClient(token=st.session_state.get("token"))


st.title("DB Sentinel")

if "token" not in st.session_state:
    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Sign in"):
            try:
                st.session_state["token"] = ApiClient().login(email, password)
                st.rerun()
            except Exception:
                st.error("Sign-in failed. Check your email and password.")
    st.stop()

st.success("Signed in. Pick a page in the sidebar.")
try:
    st.caption(f"API version {client().health()['version']}")
except Exception:
    st.warning("The API is not reachable.")
