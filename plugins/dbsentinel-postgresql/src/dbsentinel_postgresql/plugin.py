"""PostgreSQL plugin. Probes read only catalog and statistics views (Rules for plugins).

Least-privilege login: GRANT pg_monitor TO <monitor_login>; see specs/engines/postgresql.md.
"""

from __future__ import annotations

import time
from typing import Any, ClassVar

import asyncpg
from pydantic import BaseModel, SecretStr

from dbsentinel.domain.models import Capability, MetricGroup, Sample, Snapshot
from dbsentinel.plugins.protocols import (
    InstanceConfig,
    MetricDef,
    PrivilegeReport,
    Probe,
    ProbeContext,
    RecommendationRule,
)

SUPPORTED_MAJOR_VERSIONS = (18,)


class PostgresConfig(BaseModel):
    sslmode: str = "verify-full"
    application_name: str = "dbsentinel"


class HealthProbe:
    group = MetricGroup.HEALTH
    default_interval_s = 30

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        started = time.perf_counter()
        await conn.fetchval("SELECT 1")
        latency_ms = (time.perf_counter() - started) * 1000
        return [
            Sample(time=ctx.now, instance_id=ctx.instance_id, metric="up", value=1.0),
            Sample(
                time=ctx.now,
                instance_id=ctx.instance_id,
                metric="probe_latency_ms",
                value=latency_ms,
            ),
        ]


CONNECTIONS_SQL = """
SELECT
  count(*) FILTER (WHERE state = 'active') AS active,
  count(*) FILTER (WHERE state = 'idle') AS idle,
  count(*) FILTER (WHERE state LIKE 'idle in transaction%') AS idle_in_txn,
  current_setting('max_connections')::int AS max_conn
FROM pg_stat_activity
WHERE backend_type = 'client backend'
"""


class ConnectionsProbe:
    group = MetricGroup.CONNECTIONS
    default_interval_s = 60

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        row = await conn.fetchrow(CONNECTIONS_SQL)
        active, idle, max_conn = row["active"], row["idle"], row["max_conn"]
        values = {
            "connections_active": float(active),
            "connections_idle": float(idle),
            "connections_max": float(max_conn),
            "idle_in_txn_count": float(row["idle_in_txn"]),
            "connections_used_pct": 100.0 * (active + idle) / max_conn if max_conn else 0.0,
        }
        return [
            Sample(time=ctx.now, instance_id=ctx.instance_id, metric=k, value=v)
            for k, v in values.items()
        ]


METRIC_MAP: dict[str, MetricDef] = {
    "up": MetricDef("up", MetricGroup.HEALTH, "0 or 1", "gauge", "SELECT 1"),
    "probe_latency_ms": MetricDef(
        "probe_latency_ms", MetricGroup.HEALTH, "ms", "gauge", "collector round trip"
    ),
    "connections_active": MetricDef(
        "connections_active", MetricGroup.CONNECTIONS, "count", "gauge", "pg_stat_activity"
    ),
    "connections_idle": MetricDef(
        "connections_idle", MetricGroup.CONNECTIONS, "count", "gauge", "pg_stat_activity"
    ),
    "connections_max": MetricDef(
        "connections_max", MetricGroup.CONNECTIONS, "count", "gauge", "max_connections"
    ),
    "connections_used_pct": MetricDef(
        "connections_used_pct", MetricGroup.CONNECTIONS, "%", "gauge", "derived"
    ),
    "idle_in_txn_count": MetricDef(
        "idle_in_txn_count", MetricGroup.CONNECTIONS, "count", "gauge", "pg_stat_activity"
    ),
}

# Roles that let a login change data or schema; FR-INV-002 flags any of them.
_WRITE_ROLE_ATTRS_SQL = """
SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls,
       pg_has_role(current_user, 'pg_write_all_data', 'MEMBER') AS write_all,
       pg_has_role(current_user, 'pg_monitor', 'MEMBER') AS monitor,
       current_setting('server_version_num')::int AS version_num,
       version() AS version
FROM pg_roles WHERE rolname = current_user
"""


class PostgresPlugin:
    name = "postgresql"
    version = "0.1.0"
    supported_versions = SUPPORTED_MAJOR_VERSIONS
    capabilities: ClassVar[set[Capability]] = {Capability.HEALTH, Capability.CONNECTIONS}

    def config_schema(self) -> type[BaseModel]:
        return PostgresConfig

    async def connect(self, cfg: InstanceConfig, secret: SecretStr) -> Any:
        """secret is a full DSN resolved from the instance's credential_ref."""
        return await asyncpg.connect(
            dsn=secret.get_secret_value(),
            timeout=10,
            server_settings={
                "application_name": "dbsentinel",
                "default_transaction_read_only": "on",
                "statement_timeout": "5000",
            },
        )

    async def check_privileges(self, conn: Any) -> PrivilegeReport:
        row = await conn.fetchrow(_WRITE_ROLE_ATTRS_SQL)
        report = PrivilegeReport(version=str(row["version"]))
        excess = {
            "superuser": row["rolsuper"],
            "createrole": row["rolcreaterole"],
            "createdb": row["rolcreatedb"],
            "bypassrls": row["rolbypassrls"],
            "pg_write_all_data": row["write_all"],
        }
        report.excess_privileges = [k for k, v in excess.items() if v]
        if not row["monitor"]:
            report.missing_grants.append("pg_monitor")
        if row["version_num"] // 10000 not in SUPPORTED_MAJOR_VERSIONS:
            report.missing_grants.append(
                f"unsupported version {row['version_num'] // 10000}; plugin supports 18"
            )
        return report

    def probes(self) -> list[Probe]:
        return [HealthProbe(), ConnectionsProbe()]

    def metric_map(self) -> dict[str, MetricDef]:
        return dict(METRIC_MAP)

    def rule_pack(self) -> list[RecommendationRule]:
        # TODO(FR-AGT-002): unused indexes, table bloat, idle-in-transaction sessions.
        return []
