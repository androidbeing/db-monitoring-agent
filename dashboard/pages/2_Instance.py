"""FR-UI-002 Instance detail: status, open alerts, charts per metric group and snapshot tables.

Reads everything through the REST API (FR-API-001); the layout logic is in instance_view.py.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import streamlit as st
from dashboard import instance_view as view
from dashboard.client import ApiClient

st.header("Instance")
if "token" not in st.session_state:
    st.info("Sign in on the home page first.")
    st.stop()

api = ApiClient(token=st.session_state["token"])
instances = {i["id"]: i for i in api.instances()}
if not instances:
    st.info("No instances are registered yet.")
    st.stop()

ids = list(instances)
wanted = st.query_params.get("instance")
iid = st.selectbox(
    "Instance",
    ids,
    index=ids.index(wanted) if wanted in instances else 0,
    format_func=lambda i: instances[i]["name"],
)
st.query_params["instance"] = iid
inst = instances[iid]

now = datetime.now(UTC)
col_range, col_days, col_labelled = st.columns([3, 2, 2])
choice = col_range.radio("Range", [*view.RANGE_PRESETS, "Custom"], horizontal=True)
if choice == "Custom":
    today = now.date()
    picked = col_days.date_input(
        "Days (UTC)",
        value=(today - timedelta(days=6), today),
        min_value=today - timedelta(days=89),
        max_value=today,
    )
    if not isinstance(picked, tuple) or len(picked) != 2:
        st.info("Pick a start day and an end day.")
        st.stop()
    try:
        start, end = view.custom_range(picked[0], picked[1], now)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
else:
    start, end = view.preset_range(choice, now)
labelled = col_labelled.toggle("Per table and replica series")

status = api.instance_status(iid)
counts = view.open_alert_counts(api.alerts(instance_id=iid))
st.subheader(inst["name"])
st.caption(f"{inst['engine']} · {inst['environment']} · team {inst['team']}")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Status", status["status"])
c2.metric("Score", "n/a" if status["score"] is None else status["score"])
c3.metric("Critical alerts", counts["critical"])
c4.metric("Warning alerts", counts["warning"])
if status["reasons"]:
    st.write("Reasons: " + "; ".join(status["reasons"]))

groups = view.chart_metrics(api.catalog(), inst["engine"])
names = [m for metrics in groups.values() for m in metrics]
data: dict[str, Any] = (
    api.metrics(iid, names, start, end, labelled=labelled)
    if names
    else {"series": [], "step_s": None, "source": None}
)
range_text = f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC"
if data["step_s"]:
    range_text += f" · {data['step_s']} s buckets from {data['source']}"
st.caption(range_text)


def show_snapshot(
    kind: str,
    title: str,
    rows: Callable[[Mapping[str, Any]], list[dict[str, Any]]],
    empty: str,
    *,
    fresh_only: bool = False,
) -> None:
    st.markdown(f"**{title}**")
    snap = api.snapshot(iid, kind, end)
    if snap is None or (fresh_only and not view.is_fresh(snap["time"], end)):
        st.caption(empty)
        return
    st.caption(view.snapshot_caption(snap["time"]))
    found = rows(snap["payload"])
    if found:
        st.dataframe(found, width="stretch", hide_index=True)
    else:
        st.caption(empty)


if not groups:
    st.info("The engine plugin for this instance lists no metrics to chart.")
    st.stop()
for group, tab in zip(groups, st.tabs([view.GROUP_TITLES[g] for g in groups]), strict=True):
    with tab:
        charts = view.group_charts(groups[group], data["series"], labelled=labelled)
        if not charts:
            st.info("No data for this group in the selected range.")
        for chart in charts:
            st.plotly_chart(view.build_figure(chart), width="stretch")
        if group == "connections":
            show_snapshot("sessions", "Busiest sessions", view.session_rows, "No busy sessions.")
        elif group == "queries":
            show_snapshot("top_queries", "Top queries", view.top_query_rows, "No query data.")
        elif group == "locks":
            show_snapshot(
                "blocking_chain",
                "Blocking chains",
                view.blocking_rows,
                "No blocked sessions at the end of the range.",
                fresh_only=True,
            )
        elif group == "maintenance":
            show_snapshot(
                "unused_indexes", "Unused indexes", view.unused_index_rows, "No unused indexes."
            )
