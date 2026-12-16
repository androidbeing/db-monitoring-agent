"""Engine plugin contract (spec: Engine plugin design, ADR 0003).

The core never imports a database driver. Each engine ships as its own package that
implements EnginePlugin and registers under the "dbsentinel.engines" entry point.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from pydantic import BaseModel, SecretStr

from dbsentinel.domain.models import Capability, MetricGroup, Sample, Snapshot


class InstanceConfig(BaseModel):
    instance_id: UUID
    host: str
    port: int
    database: str
    options: dict[str, Any] = {}


@dataclass(frozen=True)
class MetricDef:
    name: str
    group: MetricGroup
    unit: str
    kind: str  # gauge, counter, list
    source: str  # engine view or function the value comes from
    rate_metric: str | None = None  # counters: the per-second rate written beside the raw value


@dataclass
class PrivilegeReport:
    """Result of FR-INV-002. A login with write grants beyond the allowed set is flagged."""

    version: str | None = None
    missing_grants: list[str] = field(default_factory=list)
    excess_privileges: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.excess_privileges)


@dataclass(frozen=True)
class ProbeContext:
    instance_id: UUID
    now: datetime
    statement_timeout_s: float
    # Per-instance collection options, for example slow_query_threshold_ms and store_query_text.
    options: Mapping[str, Any] = field(default_factory=dict)


class CapabilityGap(Exception):  # noqa: N818 - it reports a gap, not a failure
    """Raised by a probe whose optional extension or permission is missing (Rules for plugins).

    The collector records it on the instance as a capability gap, not as a failed probe.
    """


@dataclass(frozen=True)
class RecommendationRule:
    type: str
    description: str


class Connection(Protocol):
    async def close(self) -> None: ...


@runtime_checkable
class Probe(Protocol):
    group: MetricGroup
    default_interval_s: int

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]: ...


@runtime_checkable
class EnginePlugin(Protocol):
    name: str
    version: str
    supported_versions: tuple[int, ...]
    capabilities: set[Capability]

    def config_schema(self) -> type[BaseModel]: ...

    async def connect(self, cfg: InstanceConfig, secret: SecretStr) -> Any: ...

    async def check_privileges(self, conn: Any) -> PrivilegeReport: ...

    def probes(self) -> list[Probe]: ...

    def metric_map(self) -> dict[str, MetricDef]: ...

    def rule_pack(self) -> list[RecommendationRule]: ...
