"""FR-API-001, FR-COL-005 and the auth rules in specs/000-product-spec.md (Security)."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from dbsentinel.domain.models import Role


@pytest.mark.fr("FR-API-001")
def test_fr_api_001_openapi_schema_is_published(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/api/v1/instances" in schema["paths"]
    assert client.get("/docs").status_code == 200


@pytest.mark.fr("FR-COL-005")
def test_fr_col_005_health_endpoints(
    client: TestClient, auth_headers: Callable[[Role], dict[str, str]]
) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/api/v1/health/collector").status_code == 401
    assert (
        client.get("/api/v1/health/collector", headers=auth_headers(Role.VIEWER)).status_code == 403
    )
    resp = client.get("/api/v1/health/collector", headers=auth_headers(Role.ADMIN))
    assert resp.status_code == 200 and "instances" in resp.json()


def test_login_rejects_wrong_password(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/auth/token", json={"email": "admin@example.com", "password": "wrong"}
    )
    assert resp.status_code == 401


def test_refresh_token_cannot_be_used_as_access_token(client: TestClient) -> None:
    tokens = client.post(
        "/api/v1/auth/token", json={"email": "admin@example.com", "password": "test-password"}
    ).json()
    headers = {"Authorization": f"Bearer {tokens['refresh_token']}"}
    assert client.get("/api/v1/instances", headers=headers).status_code == 401
    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200
    bad = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert bad.status_code == 401


def test_plugins_endpoint_lists_postgresql(
    client: TestClient, auth_headers: Callable[[Role], dict[str, str]]
) -> None:
    plugins = client.get("/api/v1/plugins", headers=auth_headers(Role.ADMIN)).json()
    assert {
        "name": "postgresql",
        "version": "0.3.0",
        "supported_versions": [18],
        "capabilities": [
            "capacity",
            "connections",
            "health",
            "locks",
            "maintenance",
            "queries",
            "replication",
        ],
    } in plugins
