"""Instance detail page (FR-UI-002): the view functions, and the page run against the real API."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from dashboard import instance_view as view
from fastapi import FastAPI
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from dbsentinel.api.state import AppState
from dbsentinel.domain.models import Role, Sample, Snapshot, utcnow

Headers = Callable[[Role], dict[str, str]]
PAGE = Path(__file__).resolve().parents[2] / "dashboard" / "pages" / "2_Instance.py"
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _entry(name: str, group: str, unit: str, kind: str = "gauge") -> dict[str, Any]:
    return {"name": name, "group": group, "unit": unit, "kind": kind, "engines": ["postgresql"]}


def _series(metric: str, unit: str, *points: float, **labels: str) -> dict[str, Any]:
    return {
        "metric": metric,
        "unit": unit,
        "labels": labels,
        "points": [
            {"time": f"2026-12-17T11:0{i}:00Z", "avg": v, "min": v - 1, "max": v + 1, "count": 2}
            for i, v in enumerate(points)
        ],
    }


@pytest.mark.fr("FR-UI-002")
def test_fr_ui_002_range_picker_presets_and_custom_days() -> None:
    assert [view.preset_range(label, NOW)[0] for label in ("1 h", "90 d")] == [
        NOW - timedelta(hours=1),
        NOW - timedelta(days=90),
    ]
    start, end = view.custom_range(date(2026, 12, 10), date(2026, 12, 11), NOW)
    assert (start, end) == (
        datetime(2026, 12, 10, tzinfo=UTC),
        datetime(2026, 12, 12, tzinfo=UTC),
    )
    _, today_end = view.custom_range(date(2026, 12, 17), date(2026, 12, 17), NOW)
    assert today_end == NOW, "never past now"
    with pytest.raises(ValueError, match="at most 90 days"):
        view.custom_range(date(2026, 9, 1), date(2026, 12, 17), NOW)
    with pytest.raises(ValueError, match="before the start"):
        view.custom_range(date(2026, 12, 12), date(2026, 12, 10), NOW)


@pytest.mark.fr("FR-UI-002")
def test_fr_ui_002_charts_only_gauges_by_group_and_unit() -> None:
    catalog = [
        _entry("deadlocks_total", "locks", "count", kind="counter"),
        _entry("deadlocks_per_s", "locks", "count per s"),
        _entry("top_queries", "queries", "queries", kind="list"),
        _entry("server_version_num", "capacity", "number"),
        _entry("connections_used_pct", "connections", "%"),
        _entry("connections_active", "connections", "count"),
        _entry("up", "health", "0 or 1"),
        {**_entry("mssql_only", "health", "count"), "engines": ["sqlserver"]},
    ]
    groups = view.chart_metrics(catalog, "postgresql")
    assert groups == {
        "health": ["up"],
        "connections": ["connections_active", "connections_used_pct"],
        "locks": ["deadlocks_per_s"],
    }
    series = [
        _series("connections_used_pct", "%", 40, 50),
        _series("connections_active", "count", 3, 4),
        _series("connections_active", "count", 1, table="ignored"),
    ]
    charts = view.group_charts(groups["connections"], series, labelled=False)
    assert [(c.title, len(c.series)) for c in charts] == [
        ("connections_active (count)", 1),
        ("connections_used_pct (%)", 1),
    ]
    with_labels = view.group_charts(groups["connections"], series, labelled=True)
    assert len(with_labels[0].series) == 2
    assert view.group_charts(["up"], [_series("up", "0 or 1")], labelled=False) == []


@pytest.mark.fr("FR-UI-002")
def test_fr_ui_002_figure_has_a_band_for_one_series_and_steps_for_up() -> None:
    one = view.Chart(title="up", unit="0 or 1", series=[_series("up", "0 or 1", 1, 0, 1)])
    fig = view.build_figure(one)
    assert [t.name for t in fig.data] == ["up max", "min to max", "up"]
    assert fig.data[1].fill == "tonexty"
    assert fig.data[2].line.shape == "hv"
    two = view.Chart(
        title="lag",
        unit="s",
        series=[
            _series("replica_lag_s", "s", 1, 2),
            _series("replica_lag_s", "s", 5, replica="replica-b"),
        ],
    )
    names = [t.name for t in view.build_figure(two).data]
    assert names == ["replica_lag_s", "replica_lag_s (replica=replica-b)"]


@pytest.mark.fr("FR-UI-002")
def test_fr_ui_002_tables_counts_and_freshness() -> None:
    assert view.open_alert_counts(
        [
            {"state": "firing", "severity": "critical"},
            {"state": "acknowledged", "severity": "warning"},
            {"state": "resolved", "severity": "critical"},
        ]
    ) == {"critical": 1, "warning": 1}
    rows = view.session_rows(
        {
            "sessions": [
                {
                    "pid": 7,
                    "user": "app",
                    "application": None,
                    "state": "active",
                    "wait_event_type": "Lock",
                    "wait_event": "relation",
                    "query_age_s": 3.5,
                    "xact_age_s": 4.0,
                    "query_id": None,
                }
            ]
        }
    )
    assert rows[0]["waiting on"] == "Lock/relation" and rows[0]["application"] == ""
    chain = {
        "chains": [
            {
                "root_pid": 1,
                "root_user": "app",
                "root_state": "idle in transaction",
                "waiters": [{"pid": 2, "wait_s": 9.0, "wait_event_type": "Lock"}],
            }
        ]
    }
    assert view.blocking_rows(chain)[0]["waiter pid"] == 2
    assert view.is_fresh("2026-12-17T11:59:00Z", NOW)
    assert not view.is_fresh("2026-12-17T11:50:00Z", NOW)
    assert view.snapshot_caption("2026-12-17T11:59:00Z") == "Snapshot taken 2026-12-17 11:59 UTC"


@pytest.fixture
def api_through(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Sends the dashboard's HTTP calls to the app under test, so the page uses the real API."""

    def relay(method: str, url: str, **kwargs: Any) -> httpx.Response:
        kwargs.pop("timeout", None)
        resp = client.request(method, url, **kwargs)
        return httpx.Response(
            resp.status_code,
            content=resp.content,
            headers=dict(resp.headers),
            request=httpx.Request(method, str(resp.request.url)),
        )

    def get(url: str, **kwargs: Any) -> httpx.Response:
        return relay("GET", url, **kwargs)

    def post(url: str, **kwargs: Any) -> httpx.Response:
        return relay("POST", url, **kwargs)

    monkeypatch.setenv("DBSENTINEL_API_URL", "http://testserver")
    monkeypatch.setattr("dashboard.client.httpx.get", get)
    monkeypatch.setattr("dashboard.client.httpx.post", post)
    yield


@pytest.mark.fr("FR-UI-002")
@pytest.mark.usefixtures("api_through")
async def test_fr_ui_002_page_shows_status_charts_and_tables_from_the_api(
    app: FastAPI, client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    admin = auth_headers(Role.ADMIN)
    iid = UUID(client.post("/api/v1/instances", json=sample_instance, headers=admin).json()["id"])
    state: AppState = app.state.dbsentinel
    now = utcnow()
    await state.metrics.write_samples(
        [
            Sample(time=now - timedelta(minutes=m), instance_id=iid, metric=metric, value=v)
            for m in range(1, 30, 5)
            for metric, v in (("up", 1.0), ("connections_used_pct", 42.0))
        ]
    )
    await state.metrics.write_snapshot(
        Snapshot(
            time=now - timedelta(minutes=1),
            instance_id=iid,
            kind="top_queries",
            payload={
                "queries": [
                    {"query_id": "11", "calls": 3, "total_ms": 9.0, "mean_ms": 3.0, "rows": 1}
                ]
            },
        )
    )
    await state.metrics.write_snapshot(
        Snapshot(
            time=now - timedelta(minutes=1),
            instance_id=iid,
            kind="sessions",
            payload={"total": 0, "sessions": []},
        )
    )
    token = admin["Authorization"].removeprefix("Bearer ")

    at = AppTest.from_file(str(PAGE), default_timeout=30)
    at.session_state["token"] = token
    at.query_params["instance"] = str(iid)
    at.run()

    assert not at.exception, at.exception
    assert at.selectbox[0].value == str(iid)
    assert [m.label for m in at.metric] == ["Status", "Score", "Critical alerts", "Warning alerts"]
    assert at.metric[0].value == "green"
    tabs = [t.label for t in at.tabs]
    assert tabs[:3] == ["Health", "Connections", "Throughput"]
    assert len(at.get("plotly_chart")) == 2, "up and connections used have data"
    infos = [i.value for i in at.info]
    assert "No data for this group in the selected range." in infos
    captions = [c.value for c in at.caption]
    assert "No busy sessions." in captions
    assert "No blocked sessions at the end of the range." in captions
    [queries] = [d for d in at.dataframe if "query id" in d.value.columns]
    assert list(queries.value["query id"]) == ["11"]

    at.radio[0].set_value("Custom").run()
    assert not at.exception, at.exception
    assert any("UTC" in c.value and "buckets" in c.value for c in at.caption)


@pytest.mark.fr("FR-UI-002")
def test_fr_ui_002_page_asks_to_sign_in_first() -> None:
    at = AppTest.from_file(str(PAGE), default_timeout=30)
    at.run()
    assert [i.value for i in at.info] == ["Sign in on the home page first."]
