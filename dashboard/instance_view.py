"""FR-UI-002 Instance detail: everything the page shows, as plain functions the tests can call.

The page (pages/2_Instance.py) only lays these out with Streamlit. Data comes from the REST API.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import plotly.graph_objects as go

RANGE_PRESETS: dict[str, timedelta] = {
    "1 h": timedelta(hours=1),
    "6 h": timedelta(hours=6),
    "24 h": timedelta(hours=24),
    "7 d": timedelta(days=7),
    "30 d": timedelta(days=30),
    "90 d": timedelta(days=90),
}
MAX_RANGE = timedelta(days=90)
GROUP_ORDER: tuple[str, ...] = (
    "health",
    "connections",
    "throughput",
    "queries",
    "latency",
    "locks",
    "cache_io",
    "replication",
    "capacity",
    "maintenance",
    "errors",
)
GROUP_TITLES: dict[str, str] = {
    "health": "Health",
    "connections": "Connections",
    "throughput": "Throughput",
    "queries": "Queries",
    "latency": "Latency",
    "locks": "Locks",
    "cache_io": "Cache and I/O",
    "replication": "Replication",
    "capacity": "Capacity",
    "maintenance": "Maintenance",
    "errors": "Errors",
}
HIDDEN_METRICS = frozenset({"server_version_num"})
STEP_LINE_METRICS = frozenset({"up", "is_replica"})
BLOCKING_FRESH_FOR = timedelta(minutes=2)


def preset_range(label: str, now: datetime) -> tuple[datetime, datetime]:
    return now - RANGE_PRESETS[label], now


def custom_range(first: date, last: date, now: datetime) -> tuple[datetime, datetime]:
    """Whole UTC days from the start of `first` to the end of `last`, never past now."""
    if last < first:
        raise ValueError("The end date is before the start date.")
    start = datetime.combine(first, time(), tzinfo=UTC)
    end = min(datetime.combine(last + timedelta(days=1), time(), tzinfo=UTC), now)
    if end - start > MAX_RANGE:
        raise ValueError("Pick a range of at most 90 days.")
    if end <= start:
        raise ValueError("The range starts in the future.")
    return start, end


def chart_metrics(catalog: Iterable[Mapping[str, Any]], engine: str) -> dict[str, list[str]]:
    """Gauge metrics of the engine by group, in page order. Raw counters and lists are left out;
    the per-second rate beside each counter is a gauge and is kept."""
    by_group: dict[str, list[str]] = defaultdict(list)
    for e in catalog:
        if e["kind"] != "gauge" or e["name"] in HIDDEN_METRICS or engine not in e["engines"]:
            continue
        by_group[e["group"]].append(e["name"])
    return {g: sorted(by_group[g]) for g in GROUP_ORDER if by_group.get(g)}


def series_label(metric: str, labels: Mapping[str, str]) -> str:
    if not labels:
        return metric
    return f"{metric} ({', '.join(f'{k}={v}' for k, v in sorted(labels.items()))})"


@dataclass
class Chart:
    title: str
    unit: str
    series: list[dict[str, Any]] = field(default_factory=list)

    @property
    def has_points(self) -> bool:
        return any(s["points"] for s in self.series)


def group_charts(
    metrics: Sequence[str], series: Iterable[Mapping[str, Any]], *, labelled: bool
) -> list[Chart]:
    """One chart per unit in a metric group, in the order the metrics are listed. Charts with no
    points are left out, so the page can say the group has no data."""
    wanted = set(metrics)
    charts: dict[str, Chart] = {}
    for s in series:
        if s["metric"] not in wanted or (s["labels"] and not labelled):
            continue
        unit = s.get("unit") or ""
        if unit not in charts:
            charts[unit] = Chart(title="", unit=unit)
        charts[unit].series.append(dict(s))
    order = {m: i for i, m in enumerate(metrics)}
    out = []
    for chart in charts.values():
        chart.series.sort(
            key=lambda s: (order[s["metric"]], json.dumps(s["labels"], sort_keys=True))
        )
        names = list(dict.fromkeys(s["metric"] for s in chart.series))
        chart.title = ", ".join(names) + (f" ({chart.unit})" if chart.unit else "")
        if chart.has_points:
            out.append(chart)
    out.sort(key=lambda c: order[c.series[0]["metric"]])
    return out


def build_figure(chart: Chart) -> go.Figure:
    """A line per series (bucket average). A chart with one series also gets a min to max band."""
    fig = go.Figure()
    drawn = [s for s in chart.series if s["points"]]
    for s in drawn:
        times = [p["time"] for p in s["points"]]
        shape = "hv" if s["metric"] in STEP_LINE_METRICS else "linear"
        name = series_label(s["metric"], s["labels"])
        if len(drawn) == 1:
            fig.add_trace(
                go.Scatter(
                    x=times,
                    y=[p["max"] for p in s["points"]],
                    mode="lines",
                    line={"width": 0, "shape": shape},
                    name=f"{name} max",
                    showlegend=False,
                    hoverinfo="skip",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=times,
                    y=[p["min"] for p in s["points"]],
                    mode="lines",
                    line={"width": 0, "shape": shape},
                    fill="tonexty",
                    name="min to max",
                    opacity=0.3,
                    hoverinfo="skip",
                )
            )
        fig.add_trace(
            go.Scatter(
                x=times,
                y=[p["avg"] for p in s["points"]],
                mode="lines",
                line={"shape": shape},
                name=name,
            )
        )
    fig.update_layout(
        title=chart.title,
        yaxis_title=chart.unit or None,
        height=320,
        margin={"l": 40, "r": 20, "t": 50, "b": 30},
        legend={"orientation": "h"},
    )
    return fig


def open_alert_counts(alerts: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"critical": 0, "warning": 0}
    for a in alerts:
        if a["state"] != "resolved":
            counts[a["severity"]] = counts.get(a["severity"], 0) + 1
    return counts


def top_query_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "query id": q["query_id"],
            "calls": q["calls"],
            "total ms": q["total_ms"],
            "mean ms": q["mean_ms"],
            "rows": q["rows"],
            "query": q.get("query", ""),
        }
        for q in payload.get("queries", [])
    ]


def session_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "pid": s["pid"],
            "user": s["user"],
            "application": s["application"] or "",
            "state": s["state"],
            "waiting on": "/".join(x for x in (s["wait_event_type"], s["wait_event"]) if x),
            "query age s": s["query_age_s"],
            "transaction age s": s["xact_age_s"],
            "query id": s["query_id"] or "",
        }
        for s in payload.get("sessions", [])
    ]


def blocking_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per waiter, under its root blocker."""
    rows = []
    for chain in payload.get("chains", []):
        for w in chain["waiters"]:
            rows.append(
                {
                    "root blocker pid": chain["root_pid"],
                    "root user": chain.get("root_user") or "",
                    "root state": chain.get("root_state") or "",
                    "waiter pid": w["pid"],
                    "wait s": w["wait_s"],
                    "waiting on": "/".join(
                        x for x in (w.get("wait_event_type"), w.get("wait_event")) if x
                    ),
                }
            )
    return rows


def unused_index_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {"table": i["table"], "index": i["index"], "size bytes": i["size_bytes"]}
        for i in payload.get("indexes", [])
    ]


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def is_fresh(snapshot_time: str, end: datetime, within: timedelta = BLOCKING_FRESH_FOR) -> bool:
    """A blocking chain counts only when taken shortly before the end of the range, because the
    probe writes one only while sessions are blocked."""
    return end - parse_time(snapshot_time) <= within


def snapshot_caption(snapshot_time: str) -> str:
    return f"Snapshot taken {parse_time(snapshot_time).astimezone(UTC):%Y-%m-%d %H:%M} UTC"
