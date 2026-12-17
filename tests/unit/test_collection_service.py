"""Collection service (FR-COL-012), counter rates and storage rules (FR-COL-006), FR-COL-003."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from uuid import uuid4

import pytest
from pydantic import BaseModel, SecretStr

from dbsentinel.collectors.service import CollectionService
from dbsentinel.core.config import CollectionDefaults, RetentionSettings
from dbsentinel.core.secrets import (
    AwsSecretsManagerProvider,
    EnvSecretProvider,
    SecretNotFoundError,
    SecretResolver,
    dsn_from_secret,
)
from dbsentinel.domain.models import (
    Capability,
    Engine,
    Environment,
    Instance,
    InstanceCreate,
    MetricGroup,
    Sample,
    Snapshot,
)
from dbsentinel.plugins.protocols import (
    CapabilityGap,
    InstanceConfig,
    MetricDef,
    PrivilegeReport,
    Probe,
    ProbeContext,
    RecommendationRule,
)
from dbsentinel.plugins.registry import PluginRegistry
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import InMemoryMetricStore


class FakeConn:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class HealthProbe:
    group = MetricGroup.HEALTH
    default_interval_s = 30

    def __init__(self, plugin: FakePlugin) -> None:
        self.plugin = plugin

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        if self.plugin.fail_health:
            raise ConnectionError("gone")
        return [Sample(time=ctx.now, instance_id=ctx.instance_id, metric="up", value=1.0)]


class CounterProbe:
    group = MetricGroup.THROUGHPUT
    default_interval_s = 60

    def __init__(self, plugin: FakePlugin) -> None:
        self.plugin = plugin

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        value = self.plugin.counter.pop(0)
        return [
            Sample(time=ctx.now, instance_id=ctx.instance_id, metric="tx_total", value=value),
            Sample(
                time=ctx.now,
                instance_id=ctx.instance_id,
                metric="tx_total",
                value=value * 2,
                labels={"db": "a"},
            ),
            Snapshot(time=ctx.now, instance_id=ctx.instance_id, kind="sessions", payload={"n": 1}),
        ]


class GapProbe:
    group = MetricGroup.QUERIES
    default_interval_s = 60

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        raise CapabilityGap("pg_stat_statements extension is not installed")


class FakePlugin:
    name = "postgresql"
    version = "0"
    supported_versions = (18,)
    capabilities: ClassVar[set[Capability]] = {Capability.HEALTH}

    def __init__(self) -> None:
        self.connects: list[SecretStr] = []
        self.conns: list[FakeConn] = []
        self.fail_connect = False
        self.fail_health = False
        self.counter: list[float] = []

    def config_schema(self) -> type[BaseModel]:
        return BaseModel

    async def connect(self, cfg: InstanceConfig, secret: SecretStr) -> Any:
        if self.fail_connect:
            raise OSError("connection refused")
        self.connects.append(secret)
        self.conns.append(FakeConn())
        return self.conns[-1]

    async def check_privileges(self, conn: Any) -> PrivilegeReport:
        return PrivilegeReport()

    def probes(self) -> list[Probe]:
        return [HealthProbe(self), CounterProbe(self), GapProbe()]

    def metric_map(self) -> dict[str, MetricDef]:
        return {
            "up": MetricDef("up", MetricGroup.HEALTH, "0 or 1", "gauge", "x"),
            "tx_total": MetricDef(
                "tx_total", MetricGroup.THROUGHPUT, "count", "counter", "x", "tx_per_s"
            ),
        }

    def rule_pack(self) -> list[RecommendationRule]:
        return []


def make_service(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[CollectionService, FakePlugin, InMemoryMetricStore, Instance]:
    monkeypatch.setenv("FAKE_DSN", "postgresql://monitor:pw@db.example.internal/app")
    repo = InstanceRepository()
    instance = repo.add(
        InstanceCreate(
            name="orders-db",
            engine=Engine.POSTGRESQL,
            host="db.example.internal",
            port=5432,
            database="app",
            environment=Environment.PROD,
            team="monitoring",
            credential_ref="env:FAKE_DSN",
        )
    )
    plugin = FakePlugin()
    registry = PluginRegistry()
    registry.register(plugin)
    store = InMemoryMetricStore()
    service = CollectionService(
        repo,
        registry,
        SecretResolver(EnvSecretProvider()),
        store,
        CollectionDefaults(),
        RetentionSettings(),
    )
    return service, plugin, store, instance


@pytest.mark.fr("FR-COL-012")
async def test_fr_col_012_collects_registered_instances_on_one_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, plugin, store, instance = make_service(monkeypatch)
    await service.sync()
    assert set(service.collectors[instance.id].groups) == {
        MetricGroup.HEALTH,
        MetricGroup.THROUGHPUT,
        MetricGroup.QUERIES,
    }
    plugin.counter = [10.0, 20.0]
    await service.collect(instance.id, MetricGroup.HEALTH)
    await service.collect(instance.id, MetricGroup.THROUGHPUT)
    assert len(plugin.connects) == 1, "one connection per instance, reused across groups"
    assert plugin.connects[0].get_secret_value().startswith("postgresql://")
    assert (await store.latest(instance.id))["up"] == 1.0
    assert str(instance.id) in service.last_run


@pytest.mark.fr("FR-COL-012")
async def test_fr_col_012_capability_gap_is_recorded_not_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _, instance = make_service(monkeypatch)
    await service.sync()
    [result] = await service.collect(instance.id, MetricGroup.QUERIES)
    assert result.ok and result.gap
    assert "pg_stat_statements" in service.collectors[instance.id].gaps["queries"]


@pytest.mark.fr("FR-COL-012")
@pytest.mark.fr("FR-COL-003")
async def test_fr_col_012_failed_health_counts_toward_down_and_reconnects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, plugin, store, instance = make_service(monkeypatch)
    downs: list[Instance] = []

    async def on_down(i: Instance) -> None:
        downs.append(i)

    service.on_down = on_down
    await service.sync()
    service.collectors[instance.id].on_down = on_down
    await service.collect(instance.id, MetricGroup.HEALTH)
    plugin.fail_health = True
    await service.collect(instance.id, MetricGroup.HEALTH)
    assert plugin.conns[0].closed, "a failed session is closed, not reused"
    assert (await store.latest(instance.id))["health_probe_failures"] == 1.0
    assert (await store.latest(instance.id))["up"] == 1.0, "not down after one failure"
    plugin.fail_health = False
    plugin.fail_connect = True
    await service.collect(instance.id, MetricGroup.HEALTH)
    await service.collect(instance.id, MetricGroup.HEALTH)
    latest = await store.latest(instance.id)
    assert latest["up"] == 0.0 and latest["health_probe_failures"] == 3.0
    assert downs == [instance], "down is reported once, on the third failure"
    await service.collect(instance.id, MetricGroup.HEALTH)
    assert len(downs) == 1
    plugin.fail_connect = False
    await service.collect(instance.id, MetricGroup.HEALTH)
    assert (await store.latest(instance.id))["up"] == 1.0
    assert len(plugin.connects) == 2, "reconnects after the failure"


@pytest.mark.fr("FR-COL-012")
async def test_fr_col_012_disabled_instance_stops_collecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, plugin, _, instance = make_service(monkeypatch)
    await service.sync()
    await service.collect(instance.id, MetricGroup.HEALTH)
    service.instances.disable(instance.id)
    await service.sync()
    assert instance.id not in service.collectors
    assert plugin.conns[0].closed
    assert str(instance.id) not in service.last_run


@pytest.mark.fr("FR-COL-006")
async def test_fr_col_006_counter_rate_written_beside_raw_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, plugin, store, instance = make_service(monkeypatch)
    await service.sync()
    collector = service.collectors[instance.id]
    plugin.counter = [100.0, 160.0, 5.0]
    t0 = datetime(2026, 12, 16, tzinfo=UTC)
    for step in range(3):
        ctx = ProbeContext(instance.id, t0 + timedelta(seconds=60 * step), 5, {})
        await collector._write(await CounterProbe(plugin).collect(None, ctx))
    rows = await store.query(instance.id, ["tx_total", "tx_per_s"], t0, t0 + timedelta(hours=1))
    raw = [s.value for s in rows if s.metric == "tx_total" and not s.labels]
    rates = [(s.value, s.labels) for s in rows if s.metric == "tx_per_s"]
    assert raw == [100.0, 160.0, 5.0], "counters are stored raw"
    assert rates == [(1.0, {}), (2.0, {"db": "a"})], "one rate per series; the reset is a gap"
    assert (await store.latest_snapshot(instance.id, "sessions")) is not None


@pytest.mark.fr("FR-COL-006")
async def test_fr_col_006_latest_ignores_labelled_samples() -> None:
    store = InMemoryMetricStore()
    iid = uuid4()
    now = datetime.now(UTC)
    await store.write_samples(
        [
            Sample(time=now, instance_id=iid, metric="bloat_ratio", value=0.1),
            Sample(
                time=now + timedelta(seconds=1),
                instance_id=iid,
                metric="bloat_ratio",
                value=0.9,
                labels={"table": "public.orders"},
            ),
        ]
    )
    assert await store.latest(iid) == {"bloat_ratio": 0.1}


class FakeSecretsClient:
    def __init__(self, value: str | None) -> None:
        self.value = value
        self.calls = 0

    def get_secret_value(self, SecretId: str) -> dict[str, Any]:  # noqa: N803 - boto3 name
        self.calls += 1
        if self.value is None:
            raise RuntimeError(f"ResourceNotFoundException for {SecretId}")
        return {"SecretString": self.value}


@pytest.mark.fr("FR-COL-012")
async def test_fr_col_012_aws_secrets_manager_resolves_and_caches() -> None:
    rds = json.dumps(
        {
            "engine": "postgres",
            "username": "dbsentinel_monitor",
            "password": "p@ss:word/1",
            "host": "orders.example.internal",
            "port": 5432,
            "dbname": "orders",
        }
    )
    client = FakeSecretsClient(rds)
    provider = AwsSecretsManagerProvider("us-east-1", client=client)
    resolver = SecretResolver(EnvSecretProvider(), provider)
    secret = await resolver.resolve("aws:dbsentinel/orders-prod")
    assert secret.get_secret_value() == (
        "postgresql://dbsentinel_monitor:p%40ss%3Aword%2F1@orders.example.internal:5432/orders"
    )
    assert "p@ss" not in repr(secret)
    await resolver.resolve("aws:dbsentinel/orders-prod")
    assert client.calls == 1, "cached"

    missing = AwsSecretsManagerProvider(client=FakeSecretsClient(None))
    with pytest.raises(SecretNotFoundError, match="could not be read"):
        await missing.resolve("aws:dbsentinel/missing")


def test_dsn_from_secret_passes_a_plain_dsn_through() -> None:
    assert dsn_from_secret(" postgresql://u:p@h/d \n") == "postgresql://u:p@h/d"
