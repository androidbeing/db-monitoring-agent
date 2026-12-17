"""Typed client for the DB Sentinel REST API. The dashboard has no database access."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import httpx

MAX_NAMES_PER_CALL = 50


class ApiClient:
    def __init__(self, base_url: str | None = None, token: str | None = None) -> None:
        self.base_url = base_url or os.environ.get("DBSENTINEL_API_URL", "http://localhost:8000")
        self.token = token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _get(self, path: str, **params: Any) -> Any:
        resp = httpx.get(
            f"{self.base_url}/api/v1{path}",
            params={k: v for k, v in params.items() if v},
            headers=self._headers(),
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def login(self, email: str, password: str) -> str:
        resp = httpx.post(
            f"{self.base_url}/api/v1/auth/token",
            json={"email": email, "password": password},
            timeout=10,
        )
        resp.raise_for_status()
        token: str = resp.json()["access_token"]
        self.token = token
        return token

    def health(self) -> dict[str, Any]:
        result: dict[str, Any] = self._get("/health")
        return result

    def instances(self, **filters: str | None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._get("/instances", **filters)
        return result

    def instance_status(self, instance_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._get(f"/instances/{instance_id}/status")
        return result

    def instance(self, instance_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._get(f"/instances/{instance_id}")
        return result

    def catalog(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._get("/metrics/catalog")
        return result

    def metrics(
        self,
        instance_id: str,
        names: list[str],
        start: datetime,
        end: datetime,
        *,
        labelled: bool = False,
    ) -> dict[str, Any]:
        """FR-API-003: bucketed series; the server picks the step and the source. Names go in
        batches of 50, the API's limit, and the series are joined."""
        result: dict[str, Any] = {"series": []}
        for i in range(0, len(names), MAX_NAMES_PER_CALL):
            part: dict[str, Any] = self._get(
                f"/instances/{instance_id}/metrics",
                names=",".join(names[i : i + MAX_NAMES_PER_CALL]),
                **{"from": start.isoformat(), "to": end.isoformat()},
                labelled="true" if labelled else None,
            )
            result = {**part, "series": result["series"] + part["series"]}
        return result

    def snapshot(self, instance_id: str, kind: str, at: datetime) -> dict[str, Any] | None:
        """FR-API-004: newest snapshot at or before `at`, or None when there is none."""
        try:
            result: dict[str, Any] = self._get(
                f"/instances/{instance_id}/snapshots/{kind}", at=at.isoformat()
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise
        return result

    def alerts(self, **filters: str | None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._get("/alerts", **filters)
        return result
