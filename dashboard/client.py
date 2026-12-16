"""Typed client for the DB Sentinel REST API. The dashboard has no database access."""

from __future__ import annotations

import os
from typing import Any

import httpx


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
