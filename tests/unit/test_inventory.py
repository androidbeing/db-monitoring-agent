"""FR-INV-001, FR-INV-003, FR-INV-004."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from dbsentinel.domain.models import Role

AuthHeaders = Callable[[Role], dict[str, str]]


@pytest.mark.fr("FR-INV-001")
def test_fr_inv_001_register_returns_201_and_lists(
    client: TestClient, auth_headers: AuthHeaders, sample_instance: dict[str, object]
) -> None:
    resp = client.post("/api/v1/instances", json=sample_instance, headers=auth_headers(Role.ADMIN))
    assert resp.status_code == 201
    instance_id = resp.json()["id"]
    listed = client.get("/api/v1/instances", headers=auth_headers(Role.VIEWER)).json()
    assert [i["id"] for i in listed] == [instance_id]


@pytest.mark.fr("FR-INV-001")
def test_fr_inv_001_missing_fields_return_422(
    client: TestClient, auth_headers: AuthHeaders
) -> None:
    resp = client.post("/api/v1/instances", json={"name": "x"}, headers=auth_headers(Role.ADMIN))
    assert resp.status_code == 422


@pytest.mark.fr("FR-INV-001")
def test_fr_inv_001_rejects_inline_dsn_as_credential_ref(
    client: TestClient, auth_headers: AuthHeaders, sample_instance: dict[str, object]
) -> None:
    bad = {**sample_instance, "credential_ref": "env:postgresql://user:pw@host/db"}
    resp = client.post("/api/v1/instances", json=bad, headers=auth_headers(Role.ADMIN))
    assert resp.status_code == 422


@pytest.mark.fr("FR-INV-001")
def test_fr_inv_001_only_admin_registers(
    client: TestClient, auth_headers: AuthHeaders, sample_instance: dict[str, object]
) -> None:
    resp = client.post(
        "/api/v1/instances", json=sample_instance, headers=auth_headers(Role.OPERATOR)
    )
    assert resp.status_code == 403
    assert resp.headers["content-type"].startswith("application/problem+json")


@pytest.mark.fr("FR-INV-003")
def test_fr_inv_003_filters_combine_with_and(
    client: TestClient, auth_headers: AuthHeaders, sample_instance: dict[str, object]
) -> None:
    admin = auth_headers(Role.ADMIN)
    client.post("/api/v1/instances", json=sample_instance, headers=admin)
    client.post(
        "/api/v1/instances",
        json={**sample_instance, "name": "orders-db-staging", "environment": "staging"},
        headers=admin,
    )
    client.post(
        "/api/v1/instances",
        json={**sample_instance, "name": "billing-db", "team": "billing", "apps": []},
        headers=admin,
    )
    viewer = auth_headers(Role.VIEWER)

    def names(**params: str) -> list[str]:
        resp = client.get("/api/v1/instances", params=params, headers=viewer)
        return [i["name"] for i in resp.json()]

    assert names(team="payments") == ["orders-db-example", "orders-db-staging"]
    assert names(team="payments", environment="prod") == ["orders-db-example"]
    assert names(app="checkout", environment="staging") == ["orders-db-staging"]
    assert names(tag="tier=1", team="billing") == ["billing-db"]
    assert names(engine="sqlserver") == []


@pytest.mark.fr("FR-INV-004")
def test_fr_inv_004_disable_keeps_the_record(
    client: TestClient, auth_headers: AuthHeaders, sample_instance: dict[str, object]
) -> None:
    admin = auth_headers(Role.ADMIN)
    instance_id = client.post("/api/v1/instances", json=sample_instance, headers=admin).json()["id"]
    resp = client.delete(f"/api/v1/instances/{instance_id}", headers=admin)
    assert resp.status_code == 200 and resp.json()["enabled"] is False
    assert client.get("/api/v1/instances", headers=admin).json() == []
    assert client.get(f"/api/v1/instances/{instance_id}", headers=admin).status_code == 200
