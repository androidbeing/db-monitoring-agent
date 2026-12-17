"""Alert and rule API (FR-ALR-007), lifecycle over HTTP (FR-ALR-002), email sending (FR-ALR-004)
and the collector's availability hook (FR-ALR-006)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from dbsentinel.agent.alerting import AlertEngine
from dbsentinel.api.state import AppState
from dbsentinel.core.config import AlertingSettings, AlertRoute, SmtpSettings
from dbsentinel.domain.models import MetricGroup, Role, Sample, utcnow
from dbsentinel.notify.channels import EmailChannel, Notification
from dbsentinel.storage.alert_repo import AlertRepository
from tests.unit.test_alert_engine import FakeChannel
from tests.unit.test_collection_service import make_service

Headers = Callable[[Role], dict[str, str]]


def _state(app: FastAPI) -> AppState:
    state: AppState = app.state.dbsentinel
    return state


async def _fire_down_alert(app: FastAPI, client: TestClient, headers: Headers, body: Any) -> str:
    state = _state(app)
    iid = client.post("/api/v1/instances", json=body, headers=headers(Role.ADMIN)).json()["id"]
    instance = state.instances.get(UUID(iid))
    assert instance is not None
    await state.metrics.write_samples(
        [Sample(time=utcnow(), instance_id=instance.id, metric="up", value=0.0)]
    )
    assert state.alert_engine is not None
    state.alert_engine.channel = FakeChannel()
    await state.alert_engine.evaluate_all()
    [alert] = state.alerts.open_alerts()
    return str(alert.id)


@pytest.mark.fr("FR-ALR-007")
def test_fr_alr_007_rules_list_create_and_patch_by_role(
    client: TestClient, auth_headers: Headers
) -> None:
    rules = client.get("/api/v1/alert-rules", headers=auth_headers(Role.VIEWER)).json()
    assert {r["name"] for r in rules} == {
        "instance down",
        "connections used",
        "replica lag",
        "storage used",
    }
    new = {
        "name": "blocked sessions",
        "metric": "blocked_sessions",
        "operator": ">=",
        "warn": 1,
        "crit": 10,
        "for_s": 120,
    }
    assert (
        client.post("/api/v1/alert-rules", json=new, headers=auth_headers(Role.VIEWER)).status_code
        == 403
    )
    created = client.post("/api/v1/alert-rules", json=new, headers=auth_headers(Role.OPERATOR))
    assert created.status_code == 201, created.text
    dup = client.post("/api/v1/alert-rules", json=new, headers=auth_headers(Role.OPERATOR))
    assert dup.status_code == 409 and dup.headers["content-type"] == "application/problem+json"
    rid = created.json()["id"]
    patched = client.patch(
        f"/api/v1/alert-rules/{rid}", json={"crit": 20}, headers=auth_headers(Role.OPERATOR)
    )
    assert patched.status_code == 200 and patched.json()["crit"] == 20
    bad = client.patch(
        f"/api/v1/alert-rules/{rid}", json={"warn": 50}, headers=auth_headers(Role.OPERATOR)
    )
    assert bad.status_code == 422 and "warning level" in bad.json()["title"]


@pytest.mark.fr("FR-ALR-006")
def test_fr_alr_006_instance_down_rule_cannot_be_disabled(
    client: TestClient, auth_headers: Headers
) -> None:
    rules = client.get("/api/v1/alert-rules", headers=auth_headers(Role.VIEWER)).json()
    down = next(r for r in rules if r["metric"] == "up")
    resp = client.patch(
        f"/api/v1/alert-rules/{down['id']}",
        json={"enabled": False},
        headers=auth_headers(Role.OPERATOR),
    )
    assert resp.status_code == 409
    lag = next(r for r in rules if r["metric"] == "replica_lag_s")
    resp = client.patch(
        f"/api/v1/alert-rules/{lag['id']}",
        json={"enabled": False},
        headers=auth_headers(Role.OPERATOR),
    )
    assert resp.status_code == 200 and resp.json()["enabled"] is False


@pytest.mark.fr("FR-ALR-007")
async def test_fr_alr_007_list_ack_and_silence_alerts(
    app: FastAPI,
    client: TestClient,
    auth_headers: Headers,
    sample_instance: dict[str, object],
) -> None:
    aid = await _fire_down_alert(app, client, auth_headers, sample_instance)
    viewer = auth_headers(Role.VIEWER)
    listed = client.get("/api/v1/alerts?state=firing", headers=viewer).json()
    assert [a["id"] for a in listed] == [aid]
    assert client.get("/api/v1/alerts?severity=warning", headers=viewer).json() == []
    assert client.post(f"/api/v1/alerts/{aid}/ack", headers=viewer).status_code == 403

    operator = auth_headers(Role.OPERATOR)
    acked = client.post(f"/api/v1/alerts/{aid}/ack", json={"note": "on it"}, headers=operator)
    assert acked.status_code == 200 and acked.json()["acked_by"] == "operator@example.com"
    assert client.post(f"/api/v1/alerts/{aid}/ack", headers=operator).status_code == 409

    until = (utcnow() + timedelta(hours=1)).isoformat()
    silenced = client.post(f"/api/v1/alerts/{aid}/silence", json={"until": until}, headers=operator)
    assert silenced.status_code == 200 and silenced.json()["state"] == "silenced"
    too_long = (utcnow() + timedelta(days=8)).isoformat()
    resp = client.post(f"/api/v1/alerts/{aid}/silence", json={"until": too_long}, headers=operator)
    assert resp.status_code == 422

    detail = client.get(f"/api/v1/alerts/{aid}", headers=viewer).json()
    assert [e["action"] for e in detail["history"]] == [
        "opened",
        "not sent",  # the test settings route nowhere
        "acknowledged",
        "silenced",
    ]
    assert detail["history"][-1]["actor"] == "operator@example.com"
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/v1/alerts/{missing}", headers=viewer).status_code == 404
    assert client.post(f"/api/v1/alerts/{missing}/ack", headers=operator).status_code == 404


@pytest.mark.fr("FR-ALR-004")
async def test_fr_alr_004_email_channel_sends_over_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, Any]] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            calls.append(("connect", (host, port, timeout)))

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *exc: object) -> None:
            calls.append(("quit", None))

        def starttls(self) -> None:
            calls.append(("starttls", None))

        def login(self, user: str, password: str) -> None:
            calls.append(("login", user))

        def send_message(self, msg: Any) -> None:
            calls.append(("send", msg["Subject"]))

    monkeypatch.setattr("dbsentinel.notify.channels.smtplib.SMTP", FakeSMTP)
    channel = EmailChannel(
        SmtpSettings(
            host="smtp.example.internal",
            port=587,
            username="alerts",
            password=SecretStr("pw"),
            starttls=True,
        )
    )
    await channel.send(
        Notification("k", "resolved", "orders-db-example: instance down resolved", "b", ("a@b.co",))
    )
    assert [c[0] for c in calls] == ["connect", "starttls", "login", "send", "quit"]
    assert calls[3][1] == "[RESOLVED] orders-db-example: instance down resolved"


@pytest.mark.fr("FR-ALR-006")
async def test_fr_alr_006_collector_down_opens_alert_in_the_same_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, plugin, store, instance = make_service(monkeypatch)
    repo = AlertRepository()
    repo.seed_builtin_rules()
    channel = FakeChannel()
    engine = AlertEngine(
        repo,
        service.instances,
        store,
        AlertingSettings(routes=[AlertRoute(team="monitoring", recipients=["oncall@example.com"])]),
        channel,
    )
    service.on_down = engine.on_instance_down
    await service.sync()
    plugin.fail_connect = True
    for _ in range(3):
        await service.collect(instance.id, MetricGroup.HEALTH)
    [alert] = repo.open_alerts()
    assert alert.rule_name == "instance down"
    assert [n.recipients for n in channel.sent] == [("oncall@example.com",)]
    plugin.fail_connect = False
    await service.collect(instance.id, MetricGroup.HEALTH)
    await engine.evaluate_all()
    assert repo.open_alerts() == []
