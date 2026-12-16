"""FR-HLT-001."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from dbsentinel.api.state import AppState
from dbsentinel.domain.models import Role, Sample, Status
from dbsentinel.domain.status import compute_status


@pytest.mark.fr("FR-HLT-001")
@pytest.mark.parametrize(
    ("latest", "expected", "reasons"),
    [
        ({}, Status.UNKNOWN, ["no data"]),
        ({"up": 1.0, "connections_used_pct": 40}, Status.GREEN, []),
        ({"up": 1.0, "connections_used_pct": 85}, Status.AMBER, ["connections above 80%"]),
        (
            {"up": 0.0, "connections_used_pct": 85},
            Status.RED,
            ["instance down", "connections above 80%"],
        ),
    ],
)
def test_fr_hlt_001_status_and_reasons(
    latest: dict[str, float], expected: Status, reasons: list[str]
) -> None:
    result = compute_status(uuid4(), latest)
    assert result.status == expected
    assert result.reasons == reasons


@pytest.mark.fr("FR-HLT-001")
async def test_fr_hlt_001_status_endpoint_uses_latest_samples(
    client: TestClient,
    auth_headers: Callable[[Role], dict[str, str]],
    sample_instance: dict[str, object],
) -> None:
    admin = auth_headers(Role.ADMIN)
    instance_id = client.post("/api/v1/instances", json=sample_instance, headers=admin).json()["id"]
    state: AppState = client.app.state.dbsentinel  # type: ignore[attr-defined]
    await state.metrics.write_samples(
        [Sample(time=datetime.now(UTC), instance_id=UUID(instance_id), metric="up", value=0.0)]
    )
    body = client.get(f"/api/v1/instances/{instance_id}/status", headers=admin).json()
    assert body["status"] == "red" and body["reasons"] == ["instance down"]
