"""Metric series (FR-API-003), snapshots (FR-API-004) and the metric catalog (FR-API-005)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dbsentinel.api.state import AppState
from dbsentinel.domain.models import Role, Sample, Snapshot
from dbsentinel.domain.series import bucket_start, default_step, source_for

Headers = Callable[[Role], dict[str, str]]
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _state(app: FastAPI) -> AppState:
    state: AppState = app.state.dbsentinel
    return state


def _register(client: TestClient, headers: Headers, body: dict[str, object]) -> UUID:
    resp = client.post("/api/v1/instances", json=body, headers=headers(Role.ADMIN))
    assert resp.status_code == 201, resp.text
    return UUID(resp.json()["id"])


def _sample(iid: UUID, minutes: float, metric: str, value: float, **labels: str) -> Sample:
    return Sample(
        time=T0 + timedelta(minutes=minutes),
        instance_id=iid,
        metric=metric,
        value=value,
        labels=labels,
    )


def _get(client: TestClient, headers: Headers, iid: UUID, **params: Any) -> Any:
    return client.get(
        f"/api/v1/instances/{iid}/metrics", params=params, headers=headers(Role.VIEWER)
    )


RANGE = {"from": "2026-12-01T10:00:00Z", "to": "2026-12-01T11:00:00Z"}


@pytest.mark.fr("FR-API-003")
@pytest.mark.parametrize(
    ("span", "step"),
    [
        (timedelta(hours=1), 60),
        (timedelta(hours=6), 60),
        (timedelta(hours=24), 300),
        (timedelta(days=7), 900),
        (timedelta(days=30), 3600),
        (timedelta(days=90), 21600),
    ],
)
def test_fr_api_003_default_step_gives_at_most_720_buckets(span: timedelta, step: int) -> None:
    assert default_step(T0, T0 + span) == step


@pytest.mark.fr("FR-API-003")
def test_fr_api_003_buckets_align_to_utc_and_step_picks_the_source() -> None:
    t = datetime(2026, 12, 1, 23, 59, 59, tzinfo=UTC)
    assert bucket_start(t, 86400) == datetime(2026, 12, 1, tzinfo=UTC)
    assert bucket_start(t, 300) == datetime(2026, 12, 1, 23, 55, tzinfo=UTC)
    assert [source_for(s, rollups=True).value for s in (60, 300, 900, 3600, 86400)] == [
        "raw",
        "rollup_5m",
        "rollup_5m",
        "rollup_1h",
        "rollup_1h",
    ]
    assert source_for(3600, rollups=False).value == "raw"


@pytest.mark.fr("FR-API-003")
async def test_fr_api_003_buckets_hold_avg_min_max_and_count(
    app: FastAPI, client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    await _state(app).metrics.write_samples(
        [
            _sample(iid, 0.5, "connections_used_pct", 10.0),
            _sample(iid, 2, "connections_used_pct", 30.0),
            _sample(iid, 4, "connections_used_pct", 50.0),
            # 5 to 10 minutes: no samples, so no bucket
            _sample(iid, 12, "connections_used_pct", 70.0),
            _sample(iid, 1, "bloat_ratio", 0.9, table="public.orders"),
            _sample(iid, 1, "bloat_ratio", 0.2),
        ]
    )
    resp = _get(
        client,
        auth_headers,
        iid,
        names="connections_used_pct,bloat_ratio,replica_lag_s",
        step=300,
        **RANGE,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["from"] == "2026-12-01T10:00:00Z" and body["step_s"] == 300
    assert body["source"] == "raw"
    used, bloat, lag = body["series"]
    assert (used["metric"], used["unit"], used["group"]) == (
        "connections_used_pct",
        "%",
        "connections",
    )
    assert [(p["time"], p["avg"], p["min"], p["max"], p["count"]) for p in used["points"]] == [
        ("2026-12-01T10:00:00Z", 30.0, 10.0, 50.0, 3),
        ("2026-12-01T10:10:00Z", 70.0, 70.0, 70.0, 1),
    ]
    assert bloat["labels"] == {} and [p["avg"] for p in bloat["points"]] == [0.2]
    assert lag["metric"] == "replica_lag_s" and lag["points"] == []


@pytest.mark.fr("FR-API-003")
async def test_fr_api_003_labelled_series_only_when_asked(
    app: FastAPI, client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    await _state(app).metrics.write_samples(
        [
            _sample(iid, 1, "bloat_ratio", 0.9, table="public.orders"),
            _sample(iid, 1, "bloat_ratio", 0.4, table="public.carts"),
        ]
    )
    plain = _get(client, auth_headers, iid, names="bloat_ratio", **RANGE).json()["series"]
    assert [(s["labels"], s["points"]) for s in plain] == [({}, [])]
    full = _get(client, auth_headers, iid, names="bloat_ratio", labelled="true", **RANGE).json()[
        "series"
    ]
    assert [s["labels"] for s in full] == [
        {},
        {"table": "public.carts"},
        {"table": "public.orders"},
    ]
    assert full[2]["points"][0]["avg"] == 0.9


@pytest.mark.fr("FR-API-003")
def test_fr_api_003_defaults_to_the_last_hour(
    client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    body = _get(client, auth_headers, iid, names="up").json()
    start = datetime.fromisoformat(body["from"])
    end = datetime.fromisoformat(body["to"])
    assert end - start == timedelta(hours=1)
    assert body["step_s"] == 60


@pytest.mark.fr("FR-API-003")
@pytest.mark.parametrize(
    ("params", "detail"),
    [
        ({"names": "no_such_metric"}, "unknown metric 'no_such_metric'"),
        ({"names": "top_queries"}, "unknown metric 'top_queries'"),
        ({"names": " , "}, "at least one metric"),
        ({"names": ",".join(f"m{i}" for i in range(51))}, "the limit is 50"),
        ({"names": "up", "from": "2026-12-01T11:00:00Z", "to": "2026-12-01T10:00:00Z"}, "before"),
        ({"names": "up", "from": "2026-08-01T00:00:00Z", "to": "2026-12-01T00:00:00Z"}, "90 days"),
        ({"names": "up", "step": 120}, "step must be one of"),
        (
            {
                "names": "up",
                "from": "2026-11-01T00:00:00Z",
                "to": "2026-12-01T00:00:00Z",
                "step": 300,
            },
            "more than 2000 buckets",
        ),
    ],
)
def test_fr_api_003_invalid_requests_are_422(
    client: TestClient,
    auth_headers: Headers,
    sample_instance: dict[str, object],
    params: dict[str, Any],
    detail: str,
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    resp = _get(client, auth_headers, iid, **params)
    assert resp.status_code == 422, resp.text
    assert detail in resp.json()["title"]


@pytest.mark.fr("FR-API-003")
def test_fr_api_003_needs_aware_times_a_known_instance_and_a_token(
    client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    naive = _get(client, auth_headers, iid, names="up", **{"from": "2026-12-01T10:00:00"})
    assert naive.status_code == 422
    assert _get(client, auth_headers, uuid4(), names="up").status_code == 404
    assert client.get(f"/api/v1/instances/{iid}/metrics?names=up").status_code == 401


@pytest.mark.fr("FR-API-004")
async def test_fr_api_004_snapshot_at_or_before_a_time(
    app: FastAPI, client: TestClient, auth_headers: Headers, sample_instance: dict[str, object]
) -> None:
    iid = _register(client, auth_headers, sample_instance)
    store = _state(app).metrics
    for minutes, calls in ((0, 5), (10, 9)):
        await store.write_snapshot(
            Snapshot(
                time=T0 + timedelta(minutes=minutes),
                instance_id=iid,
                kind="top_queries",
                payload={"queries": [{"query_id": "1", "calls": calls}]},
            )
        )
    url = f"/api/v1/instances/{iid}/snapshots/top_queries"
    viewer = auth_headers(Role.VIEWER)
    newest = client.get(url, headers=viewer).json()
    assert newest["payload"]["queries"][0]["calls"] == 9
    earlier = client.get(url, params={"at": "2026-12-01T10:05:00Z"}, headers=viewer).json()
    assert earlier["time"] == "2026-12-01T10:00:00Z"
    assert earlier["payload"]["queries"][0]["calls"] == 5
    before_any = client.get(url, params={"at": "2026-12-01T09:00:00Z"}, headers=viewer)
    assert before_any.status_code == 404
    assert (
        client.get(f"/api/v1/instances/{iid}/snapshots/sessions", headers=viewer).status_code == 404
    )
    assert (
        client.get(f"/api/v1/instances/{iid}/snapshots/secrets", headers=viewer).status_code == 422
    )


@pytest.mark.fr("FR-API-005")
def test_fr_api_005_catalog_lists_plugin_metrics_by_group(
    client: TestClient, auth_headers: Headers
) -> None:
    resp = client.get("/api/v1/metrics/catalog", headers=auth_headers(Role.VIEWER))
    assert resp.status_code == 200
    entries = {e["name"]: e for e in resp.json()}
    assert entries["connections_used_pct"] == {
        "name": "connections_used_pct",
        "group": "connections",
        "unit": "%",
        "kind": "gauge",
        "source": "derived",
        "engines": ["postgresql"],
    }
    assert entries["transactions_per_s"]["kind"] == "gauge"
    assert resp.json()[0]["group"] == "health"
    assert client.get("/api/v1/metrics/catalog").status_code == 401
