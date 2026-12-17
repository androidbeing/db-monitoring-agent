"""PostgreSQL 18 plugin. Probes read only catalog and statistics views (Rules for plugins).

Least-privilege login: GRANT pg_monitor TO <monitor_login>; see specs/engines/postgresql.md.
Queries live in sql.py and probes in probes.py (specs/features/008-postgresql-collector.md).
"""

from __future__ import annotations

from typing import Any, ClassVar

import asyncpg
from pydantic import BaseModel, SecretStr

from dbsentinel.domain.models import Capability, MetricGroup
from dbsentinel.plugins.protocols import (
    InstanceConfig,
    MetricDef,
    PrivilegeReport,
    Probe,
    RecommendationRule,
)
from dbsentinel_postgresql import sql
from dbsentinel_postgresql.probes import (
    ActivityProbe,
    CapacityProbe,
    ConnectionsProbe,
    HealthProbe,
    LocksProbe,
    MaintenanceProbe,
    QueriesProbe,
    ReplicationProbe,
)

SUPPORTED_MAJOR_VERSIONS = (18,)
STATEMENT_TIMEOUT_MS = 5000


class PostgresConfig(BaseModel):
    sslmode: str = "verify-full"
    application_name: str = "dbsentinel"


def _defs() -> dict[str, MetricDef]:
    g = MetricGroup
    rows: list[tuple[str, MetricGroup, str, str, str, str | None]] = [
        ("up", g.HEALTH, "0 or 1", "gauge", "SELECT 1", None),
        ("probe_latency_ms", g.HEALTH, "ms", "gauge", "collector round trip", None),
        ("connections_active", g.CONNECTIONS, "count", "gauge", "pg_stat_activity", None),
        ("connections_idle", g.CONNECTIONS, "count", "gauge", "pg_stat_activity", None),
        ("connections_max", g.CONNECTIONS, "count", "gauge", "max_connections", None),
        ("connections_used_pct", g.CONNECTIONS, "%", "gauge", "derived", None),
        ("idle_in_txn_count", g.CONNECTIONS, "count", "gauge", "pg_stat_activity", None),
        ("longest_txn_s", g.CONNECTIONS, "s", "gauge", "pg_stat_activity.xact_start", None),
        ("sessions", g.CONNECTIONS, "sessions", "list", "pg_stat_activity", None),
        ("lock_waits", g.LOCKS, "count", "gauge", "pg_locks", None),
        ("blocked_sessions", g.LOCKS, "count", "gauge", "pg_blocking_pids()", None),
        ("deadlocks_total", g.LOCKS, "count", "counter", "pg_stat_database", "deadlocks_per_s"),
        ("blocking_chain", g.LOCKS, "chains", "list", "pg_blocking_pids()", None),
        ("is_replica", g.REPLICATION, "0 or 1", "gauge", "pg_is_in_recovery()", None),
        ("replicas_connected", g.REPLICATION, "count", "gauge", "pg_stat_replication", None),
        ("replica_lag_s", g.REPLICATION, "s", "gauge", "replay_lag, replay timestamp", None),
        ("replica_lag_bytes", g.REPLICATION, "bytes", "gauge", "pg_wal_lsn_diff()", None),
        ("replication_state", g.REPLICATION, "enum", "gauge", "pg_stat_wal_receiver", None),
        ("slow_queries_count", g.QUERIES, "count", "gauge", "pg_stat_statements", None),
        ("query_latency_p50_ms", g.QUERIES, "ms", "gauge", "pg_stat_statements", None),
        ("query_latency_p95_ms", g.QUERIES, "ms", "gauge", "pg_stat_statements", None),
        ("query_latency_p99_ms", g.QUERIES, "ms", "gauge", "pg_stat_statements", None),
        ("top_queries", g.QUERIES, "queries", "list", "pg_stat_statements", None),
        ("dead_rows", g.MAINTENANCE, "count", "gauge", "pg_stat_user_tables", None),
        ("bloat_ratio", g.MAINTENANCE, "ratio", "gauge", "pg_stat_user_tables", None),
        (
            "last_vacuum_or_analyze_age_s",
            g.MAINTENANCE,
            "s",
            "gauge",
            "pg_stat_user_tables",
            None,
        ),
        ("unused_indexes", g.MAINTENANCE, "indexes", "list", "pg_stat_user_indexes", None),
        (
            "transactions_total",
            g.THROUGHPUT,
            "count",
            "counter",
            "pg_stat_database",
            "transactions_per_s",
        ),
        ("rows_read_total", g.THROUGHPUT, "rows", "counter", "pg_stat_database", "rows_read_per_s"),
        (
            "rows_written_total",
            g.THROUGHPUT,
            "rows",
            "counter",
            "pg_stat_database",
            "rows_written_per_s",
        ),
        (
            "temp_bytes_total",
            g.CACHE_IO,
            "bytes",
            "counter",
            "pg_stat_database",
            "temp_bytes_per_s",
        ),
        ("cache_hit_ratio", g.CACHE_IO, "%", "gauge", "pg_stat_database", None),
        ("rollback_ratio", g.ERRORS, "%", "gauge", "pg_stat_database", None),
        ("db_size_bytes", g.CAPACITY, "bytes", "gauge", "pg_database_size()", None),
        ("table_size_bytes", g.CAPACITY, "bytes", "gauge", "pg_total_relation_size()", None),
        ("uptime_s", g.CAPACITY, "s", "gauge", "pg_postmaster_start_time()", None),
        ("server_version_num", g.CAPACITY, "number", "gauge", "server_version_num", None),
    ]
    defs = {
        name: MetricDef(name, grp, unit, kind, src, rate)
        for name, grp, unit, kind, src, rate in rows
    }
    for d in list(defs.values()):
        if d.rate_metric:
            defs[d.rate_metric] = MetricDef(
                d.rate_metric, d.group, f"{d.unit} per s", "gauge", f"rate of {d.name}"
            )
    return defs


METRIC_MAP: dict[str, MetricDef] = _defs()


class PostgresPlugin:
    name = "postgresql"
    version = "0.3.0"
    supported_versions = SUPPORTED_MAJOR_VERSIONS
    capabilities: ClassVar[set[Capability]] = {
        Capability.HEALTH,
        Capability.CONNECTIONS,
        Capability.LOCKS,
        Capability.REPLICATION,
        Capability.QUERIES,
        Capability.MAINTENANCE,
        Capability.CAPACITY,
    }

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
                "statement_timeout": str(STATEMENT_TIMEOUT_MS),
            },
        )

    async def check_privileges(self, conn: Any) -> PrivilegeReport:
        row = await conn.fetchrow(sql.PRIVILEGES_SQL)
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
        """A fresh set per instance: the queries and activity probes keep interval state."""
        return [
            HealthProbe(),
            ConnectionsProbe(),
            LocksProbe(),
            ReplicationProbe(),
            QueriesProbe(),
            ActivityProbe(),
            MaintenanceProbe(),
            CapacityProbe(),
        ]

    def metric_map(self) -> dict[str, MetricDef]:
        return dict(METRIC_MAP)

    def rule_pack(self) -> list[RecommendationRule]:
        # TODO(FR-AGT-002): unused indexes, table bloat, idle-in-transaction sessions.
        return []
