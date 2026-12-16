from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from dbsentinel.api.main import create_app
from dbsentinel.api.state import AppState, User
from dbsentinel.core.config import Settings
from dbsentinel.core.security import hash_password
from dbsentinel.domain.models import Role

TEST_PASSWORD = "test-password"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        environment="test",
        jwt_secret=SecretStr("test-secret-that-is-long-enough-for-hs256"),
        bootstrap_admin_email="admin@example.com",
        bootstrap_admin_password=SecretStr(TEST_PASSWORD),
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    state: AppState = app.state.dbsentinel
    for role in (Role.VIEWER, Role.OPERATOR):
        email = f"{role.value}@example.com"
        state.users[email] = User(
            email=email, password_hash=hash_password(TEST_PASSWORD), role=role
        )
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth_headers(client: TestClient) -> Callable[[Role], dict[str, str]]:
    def headers(role: Role) -> dict[str, str]:
        resp = client.post(
            "/api/v1/auth/token",
            json={"email": f"{role.value}@example.com", "password": TEST_PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return headers


@pytest.fixture
def sample_instance() -> dict[str, object]:
    return {
        "name": "orders-db-example",
        "engine": "postgresql",
        "host": "db.example.internal",
        "port": 5432,
        "database": "orders",
        "environment": "prod",
        "team": "payments",
        "tags": {"tier": "1"},
        "apps": ["checkout"],
        "credential_ref": "env:SAMPLE_PG_DSN",
    }
