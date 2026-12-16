"""FR-UI-001 Fleet overview (stub): every instance with its status."""

from __future__ import annotations

import streamlit as st
from dashboard.client import ApiClient

st.header("Fleet")
if "token" not in st.session_state:
    st.info("Sign in on the home page first.")
    st.stop()

api = ApiClient(token=st.session_state["token"])
col1, col2, col3 = st.columns(3)
environment = col1.selectbox("Environment", ["", "dev", "test", "staging", "prod"])
engine = col2.selectbox("Engine", ["", "postgresql", "sqlserver"])
team = col3.text_input("Team")

rows = []
for inst in api.instances(environment=environment, engine=engine, team=team):
    status = api.instance_status(inst["id"])
    rows.append(
        {
            "name": inst["name"],
            "status": status["status"],
            "engine": inst["engine"],
            "environment": inst["environment"],
            "team": inst["team"],
            "reasons": ", ".join(status["reasons"]),
        }
    )
st.dataframe(rows, use_container_width=True)
