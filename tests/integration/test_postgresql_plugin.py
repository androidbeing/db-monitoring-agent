"""Runs the PostgreSQL plugin against a real PostgreSQL 18 (CI starts one as a service).

Set DBSENTINEL_TEST_PG_DSN to a superuser DSN to run locally, for example against
`docker compose up sample-pg`. The tests create a pg_monitor login and probe through it, so they
also prove the documented least-privilege grant is enough. FR-COL-010 needs pg_stat_statements in
shared_preload_libraries; with DBSENTINEL_TEST_REQUIRE_STATEMENTS=1 (CI) a missing one fails.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import asyncpg
import pytest
from pydantic import SecretStr

from dbsentinel.collectors.service import CollectionService
from dbsentinel.core.config import CollectionDefaults, RetentionSettings
from dbsentinel.core.secrets import EnvSecretProvider, SecretResolver
from dbsentinel.domain.models import Engine, Environment, InstanceCreate, Sample, Snapshot
from dbsentinel.plugins.protocols import CapabilityGap, InstanceConfig, ProbeContext
from dbsentinel.plugins.registry import PluginRegistry
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import InMemoryMetricStore
from dbsentinel_postgresql import probes
from dbsentinel_postgresql.plugin import PostgresPlugin

DSN = os.environ.get("DBSENTINEL_TEST_PG_DSN")
REQUIRE_STATEMENTS = os.environ.get("DBSENTINEL_TEST_REQUIRE_STATEMENTS") == "1"
MONITOR_USER = "dbsentinel_it_monitor"
MONITOR_PASSWORD = "it-monitor-password"  # test-only login on a throwaway CI database
MONITOR_LOGIN_SQL = """
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dbsentinel_it_monitor') THEN
    CREATE ROLE dbsentinel_it_monitor LOGIN PASSWORD 'it-monitor-password';
  END IF;
END $$;
GRANT pg_monitor TO dbsentinel_it_monitor;
"""

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="DBSENTINEL_TEST_PG_DSN is not set"),
]


def monitor_dsn(database: str | None = None) -> str:
    parts = urlsplit(DSN or "")
    netloc = f"{MONITOR_USER}:{MONITOR_PASSWORD}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    parts = parts._replace(netloc=netloc)
    if database:
        parts = parts._replace(path=f"/{database}")
    return urlunsplit(parts)


def cfg(iid: UUID | None = None) -> InstanceConfig:
    return InstanceConfig(
        instance_id=iid or uuid4(), host="localhost", port=5432, database="postgres"
    )


def ctx(iid: UUID | None = None, **options: Any) -> ProbeContext:
    return ProbeContext(
        instance_id=iid or uuid4(), now=datetime.now(UTC), statement_timeout_s=5, options=options
    )


def values(items: list[Sample | Snapshot]) -> dict[str, float]:
    return {s.metric: s.value for s in items if isinstance(s, Sample) and not s.labels}


def per_table(items: list[Sample | Snapshot], metric: str) -> dict[str, float]:
    return {
        s.labels["table"]: s.value
        for s in items
        if isinstance(s, Sample) and s.metric == metric and "table" in s.labels
    }


def snapshot(items: list[Sample | Snapshot], kind: str) -> dict[str, Any]:
    return next(s.payload for s in items if isinstance(s, Snapshot) and s.kind == kind)


@pytest.fixture
async def admin() -> AsyncIterator[Any]:
    conn = await asyncpg.connect(DSN)
    await conn.execute(MONITOR_LOGIN_SQL)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def monitor(admin: Any) -> AsyncIterator[Any]:
    conn = await PostgresPlugin().connect(cfg(), SecretStr(monitor_dsn()))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.mark.fr("FR-INV-002")
async def test_fr_inv_002_privilege_check_reports_version_and_grants() -> None:
    plugin = PostgresPlugin()
    conn = await plugin.connect(cfg(), SecretStr(DSN or ""))
    try:
        report = await plugin.check_privileges(conn)
    finally:
        await conn.close()
    assert report.version and "PostgreSQL 18" in report.version
    # The CI service logs in as a superuser, which the check must flag.
    assert "superuser" in report.excess_privileges and report.flagged


@pytest.mark.fr("FR-INV-002")
async def test_fr_inv_002_pg_monitor_login_is_not_flagged(monitor: Any) -> None:
    report = await PostgresPlugin().check_privileges(monitor)
    assert not report.flagged
    assert "pg_monitor" not in report.missing_grants


@pytest.mark.fr("FR-COL-004")
async def test_fr_col_004_session_is_read_only_with_statement_timeout(monitor: Any) -> None:
    assert await monitor.fetchval("SHOW default_transaction_read_only") == "on"
    assert await monitor.fetchval("SHOW statement_timeout") == "5s"
    with pytest.raises(asyncpg.exceptions.ReadOnlySQLTransactionError):
        await monitor.execute("CREATE TABLE dbsentinel_should_not_exist (id int)")


@pytest.mark.fr("FR-COL-001")
async def test_fr_col_001_health_and_connection_probes_collect(monitor: Any) -> None:
    c = ctx()
    metrics: dict[str, float] = {}
    for p in (probes.HealthProbe(), probes.ConnectionsProbe()):
        metrics |= values(await p.collect(monitor, c))
    assert metrics["up"] == 1.0
    assert 0 <= metrics["connections_used_pct"] <= 100


@pytest.mark.fr("FR-COL-007")
async def test_fr_col_007_longest_transaction_is_seen(admin: Any, monitor: Any) -> None:
    holder = await asyncpg.connect(DSN)
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute("SELECT txid_current()")
        await asyncio.sleep(1.1)
        got = values(await probes.ConnectionsProbe().collect(monitor, ctx()))
        await tx.rollback()
    finally:
        await holder.close()
    assert got["longest_txn_s"] >= 1.0
    assert got["idle_in_txn_count"] >= 1


@pytest.mark.fr("FR-COL-015")
async def test_fr_col_015_sessions_snapshot_sees_an_open_transaction(
    admin: Any, monitor: Any
) -> None:
    holder = await asyncpg.connect(DSN, server_settings={"application_name": "it-holder"})
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute("SELECT txid_current()")
        holder_pid = await holder.fetchval("SELECT pg_backend_pid()")
        own_pid = await monitor.fetchval("SELECT pg_backend_pid()")
        items = await probes.ConnectionsProbe().collect(monitor, ctx())
        await tx.rollback()
    finally:
        await holder.close()
    payload = snapshot(items, "sessions")
    by_pid = {s["pid"]: s for s in payload["sessions"]}
    assert own_pid not in by_pid
    held = by_pid[holder_pid]
    assert held["state"] == "idle in transaction"
    assert held["application"] == "it-holder"
    assert held["xact_age_s"] is not None and held["xact_age_s"] >= 0
    assert set(held) == {
        "pid",
        "user",
        "application",
        "state",
        "wait_event_type",
        "wait_event",
        "query_age_s",
        "xact_age_s",
        "query_id",
    }
    assert payload["total"] >= 1


@pytest.mark.fr("FR-COL-008")
async def test_fr_col_008_real_blocking_chain(admin: Any, monitor: Any) -> None:
    await admin.execute("CREATE TABLE IF NOT EXISTS dbsentinel_it_lock (id int)")
    blocker = await asyncpg.connect(DSN)
    waiter = await asyncpg.connect(DSN)
    try:
        tx = blocker.transaction()
        await tx.start()
        await blocker.execute("LOCK TABLE dbsentinel_it_lock IN ACCESS EXCLUSIVE MODE")
        blocker_pid = await blocker.fetchval("SELECT pg_backend_pid()")
        waiting = asyncio.create_task(waiter.fetch("SELECT * FROM dbsentinel_it_lock"))
        for _ in range(50):
            if await admin.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted"):
                break
            await asyncio.sleep(0.1)
        items = await probes.LocksProbe().collect(monitor, ctx())
        await tx.rollback()
        await waiting
    finally:
        await blocker.close()
        await waiter.close()
    got = values(items)
    assert got["lock_waits"] >= 1 and got["blocked_sessions"] >= 1
    assert "deadlocks_total" in got
    chain = next(
        c for c in snapshot(items, "blocking_chain")["chains"] if c["root_pid"] == blocker_pid
    )
    assert chain["root_state"] == "idle in transaction"
    assert chain["waiters"] and chain["max_wait_s"] >= 0


@pytest.mark.fr("FR-COL-009")
async def test_fr_col_009_primary_without_replicas(monitor: Any) -> None:
    got = values(await probes.ReplicationProbe().collect(monitor, ctx()))
    assert got == {"is_replica": 0.0, "replicas_connected": 0.0}


async def _statements_ready(admin: Any) -> bool:
    if "pg_stat_statements" not in await admin.fetchval("SHOW shared_preload_libraries"):
        return False
    await admin.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    return True


@pytest.mark.fr("FR-COL-010")
async def test_fr_col_010_slow_queries_from_pg_stat_statements(admin: Any, monitor: Any) -> None:
    if not await _statements_ready(admin):
        if REQUIRE_STATEMENTS:
            pytest.fail("pg_stat_statements is not in shared_preload_libraries")
        pytest.skip("pg_stat_statements is not preloaded on this server")
    probe = probes.QueriesProbe()
    iid = uuid4()
    assert await probe.collect(monitor, ctx(iid)) == []
    await admin.execute("SELECT pg_sleep(0.6)")
    await admin.execute("SELECT pg_sleep(0.6)")
    items = await probe.collect(monitor, ctx(iid, slow_query_threshold_ms=500))
    got = values(items)
    assert got["slow_queries_count"] >= 2
    assert got["query_latency_p99_ms"] >= 500
    top = snapshot(items, "top_queries")["queries"]
    sleeper = next(q for q in top if "pg_sleep" in q.get("query", ""))
    assert sleeper["calls"] >= 2 and sleeper["mean_ms"] >= 500
    assert "0.6" not in sleeper["query"], "literals are normalised away"


@pytest.mark.fr("FR-COL-010")
async def test_fr_col_010_missing_extension_is_a_gap_in_a_fresh_database(admin: Any) -> None:
    name = f"dbsentinel_it_{uuid4().hex[:8]}"
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        conn = await PostgresPlugin().connect(cfg(), SecretStr(monitor_dsn(name)))
        try:
            with pytest.raises(CapabilityGap):
                await probes.QueriesProbe().collect(conn, ctx())
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.mark.fr("FR-COL-011")
async def test_fr_col_011_dead_rows_bloat_and_unused_index(admin: Any, monitor: Any) -> None:
    await admin.execute(
        """
        DROP TABLE IF EXISTS dbsentinel_it_bloat;
        CREATE TABLE dbsentinel_it_bloat (id int PRIMARY KEY, note text)
            WITH (autovacuum_enabled = false);
        CREATE INDEX dbsentinel_it_bloat_note_idx ON dbsentinel_it_bloat (note);
        INSERT INTO dbsentinel_it_bloat SELECT g, 'n' || g FROM generate_series(1, 1000) g;
        DELETE FROM dbsentinel_it_bloat WHERE id <= 400;
        """
    )
    await admin.execute("SELECT pg_stat_force_next_flush()")
    table = "public.dbsentinel_it_bloat"
    items: list[Sample | Snapshot] = []
    for _ in range(30):
        items = await probes.MaintenanceProbe().collect(monitor, ctx())
        if per_table(items, "dead_rows").get(table, 0) >= 400:
            break
        await asyncio.sleep(0.5)
    assert per_table(items, "bloat_ratio")[table] == pytest.approx(0.4, abs=0.05)
    assert values(items)["dead_rows"] >= 400
    unused = [i["index"] for i in snapshot(items, "unused_indexes")["indexes"]]
    assert "dbsentinel_it_bloat_note_idx" in unused
    assert "dbsentinel_it_bloat_pkey" not in unused, "unique indexes are left out"


@pytest.mark.fr("FR-COL-013")
async def test_fr_col_013_activity_counters_and_ratios(admin: Any, monitor: Any) -> None:
    probe = probes.ActivityProbe()
    first = values(await probe.collect(monitor, ctx()))
    assert first["transactions_total"] > 0
    for _ in range(20):
        await admin.fetchval("SELECT count(*) FROM pg_class")
    await admin.execute("SELECT pg_stat_force_next_flush()")
    await asyncio.sleep(1.1)
    second = values(await probe.collect(monitor, ctx()))
    assert second["transactions_total"] >= first["transactions_total"]
    assert 0 <= second["cache_hit_ratio"] <= 100
    assert 0 <= second["rollback_ratio"] <= 100


@pytest.mark.fr("FR-COL-014")
async def test_fr_col_014_capacity(monitor: Any) -> None:
    got = values(await probes.CapacityProbe().collect(monitor, ctx()))
    assert got["db_size_bytes"] > 0 and got["uptime_s"] > 0
    assert got["server_version_num"] >= 180000


@pytest.mark.fr("FR-COL-012")
async def test_fr_col_012_service_collects_every_group_from_postgres(
    admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DBSENTINEL_IT_MONITOR_DSN", monitor_dsn())
    parts = urlsplit(DSN or "")
    repo = InstanceRepository()
    instance = repo.add(
        InstanceCreate(
            name="pilot-pg",
            engine=Engine.POSTGRESQL,
            host=parts.hostname or "localhost",
            port=parts.port or 5432,
            database=parts.path.lstrip("/") or "postgres",
            environment=Environment.TEST,
            team="monitoring",
            credential_ref="env:DBSENTINEL_IT_MONITOR_DSN",
        )
    )
    registry = PluginRegistry()
    registry.discover()
    store = InMemoryMetricStore()
    service = CollectionService(
        repo,
        registry,
        SecretResolver(EnvSecretProvider()),
        store,
        CollectionDefaults(),
        RetentionSettings(),
    )
    await service.sync()
    try:
        for group in service.collectors[instance.id].groups:
            for result in await service.collect(instance.id, group):
                assert result.ok, (group, result.error)
    finally:
        await service.shutdown()
    latest = await store.latest(instance.id)
    for metric in ("up", "connections_used_pct", "lock_waits", "is_replica", "bloat_ratio"):
        assert metric in latest, metric
    assert latest["up"] == 1.0
