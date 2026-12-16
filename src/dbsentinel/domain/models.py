"""Engine-neutral domain types shared by the API, collectors, agent and plugins."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator


class Role(StrEnum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"

    @property
    def rank(self) -> int:
        return {Role.VIEWER: 0, Role.OPERATOR: 1, Role.ADMIN: 2}[self]


class Engine(StrEnum):
    POSTGRESQL = "postgresql"  # Phase 1 pilot: PostgreSQL 18
    SQLSERVER = "sqlserver"  # Phase 2: SQL Server 2025


class Environment(StrEnum):
    DEV = "dev"
    TEST = "test"
    STAGING = "staging"
    PROD = "prod"


class MetricGroup(StrEnum):
    HEALTH = "health"
    CONNECTIONS = "connections"
    THROUGHPUT = "throughput"
    LATENCY = "latency"
    QUERIES = "queries"
    LOCKS = "locks"
    CACHE_IO = "cache_io"
    REPLICATION = "replication"
    CAPACITY = "capacity"
    MAINTENANCE = "maintenance"
    ERRORS = "errors"


class Capability(StrEnum):
    HEALTH = "health"
    CONNECTIONS = "connections"
    QUERIES = "queries"
    LOCKS = "locks"
    REPLICATION = "replication"
    CAPACITY = "capacity"
    MAINTENANCE = "maintenance"


class Status(StrEnum):
    GREEN = "green"
    AMBER = "amber"
    RED = "red"
    UNKNOWN = "unknown"


def utcnow() -> datetime:
    return datetime.now(UTC)


class InstanceCreate(BaseModel):
    """FR-INV-001: fields needed to register an instance. credential_ref, never a password."""

    name: str = Field(min_length=1, max_length=200)
    engine: Engine
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    environment: Environment
    team: str = Field(min_length=1, max_length=100)
    tags: dict[str, str] = Field(default_factory=dict)
    apps: list[str] = Field(default_factory=list)
    credential_ref: str = Field(pattern=r"^[a-z]+:.+$", examples=["env:ORDERS_DB_DSN"])
    collection_config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("credential_ref")
    @classmethod
    def _no_inline_secret(cls, value: str) -> str:
        if "://" in value or "@" in value:
            raise ValueError("credential_ref must be a reference such as env:NAME, not a DSN")
        return value


class Instance(InstanceCreate):
    id: UUID = Field(default_factory=uuid4)
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Sample(BaseModel):
    time: datetime
    instance_id: UUID
    metric: str
    value: float
    labels: dict[str, str] = Field(default_factory=dict)


class Snapshot(BaseModel):
    time: datetime
    instance_id: UUID
    kind: str  # top_queries, blocking_chain, sessions
    payload: dict[str, Any]


class InstanceStatus(BaseModel):
    instance_id: UUID
    status: Status
    score: int | None = Field(default=None, ge=0, le=100)
    reasons: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)
