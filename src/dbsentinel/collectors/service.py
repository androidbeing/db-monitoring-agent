"""Collection service: runs plugin probes for every registered instance (FR-COL-012).

For each enabled instance it keeps one connection (FR-COL-004) and runs that instance's probes
one at a time on it, each bounded by the probe timeout (FR-COL-002). Samples and snapshots go to
the metric store; counters get their rate written beside them (FR-COL-006). Failed health probes
count toward marking the instance down (FR-COL-003).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, MutableMapping
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog

from dbsentinel.collectors.runner import ProbeResult, run_probe
from dbsentinel.collectors.scheduler import CollectionScheduler
from dbsentinel.core.config import CollectionDefaults, RetentionSettings
from dbsentinel.core.secrets import SecretResolver
from dbsentinel.domain.models import Instance, MetricGroup, Sample, Snapshot, utcnow
from dbsentinel.domain.status import AvailabilityTracker
from dbsentinel.plugins.protocols import (
    EnginePlugin,
    InstanceConfig,
    MetricDef,
    Probe,
    ProbeContext,
)
from dbsentinel.plugins.registry import PluginRegistry
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import CounterRate, MetricStore

log = structlog.get_logger(__name__)

DownHandler = Callable[[Instance], Awaitable[None]]


async def _log_down(instance: Instance) -> None:
    # TODO(FR-COL-003, FR-ALR-002): raise an availability alert once the alert lifecycle lands.
    log.warning("instance_down", instance_id=str(instance.id), name=instance.name)


class InstanceCollector:
    """Collection state for one instance: its connection, its probes and a lock."""

    def __init__(
        self,
        instance: Instance,
        plugin: EnginePlugin,
        secrets: SecretResolver,
        store: MetricStore,
        rates: CounterRate,
        availability: AvailabilityTracker,
        defaults: CollectionDefaults,
        retention: RetentionSettings,
        on_down: DownHandler,
        last_run: MutableMapping[str, datetime],
    ) -> None:
        self.instance = instance
        self.plugin = plugin
        self.secrets = secrets
        self.store = store
        self.rates = rates
        self.availability = availability
        self.defaults = defaults
        self.retention = retention
        self.on_down = on_down
        self.last_run = last_run
        self.metric_defs: dict[str, MetricDef] = plugin.metric_map()
        self.probes: dict[MetricGroup, list[Probe]] = defaultdict(list)
        for probe in plugin.probes():
            self.probes[probe.group].append(probe)
        self.gaps: dict[str, str] = {}
        self._conn: Any = None
        self._lock = asyncio.Lock()  # at most one probe at a time on the one connection

    @property
    def groups(self) -> list[MetricGroup]:
        return list(self.probes)

    def _options(self) -> dict[str, Any]:
        cfg = self.instance.collection_config
        return {
            "slow_query_threshold_ms": float(
                cfg.get("slow_query_threshold_ms", self.defaults.slow_query_threshold_ms)
            ),
            "store_query_text": self.retention.store_query_text,
        }

    async def _connection(self) -> Any:
        if self._conn is None:
            secret = await self.secrets.resolve(self.instance.credential_ref)
            cfg = InstanceConfig(
                instance_id=self.instance.id,
                host=self.instance.host,
                port=self.instance.port,
                database=self.instance.database,
                options=self.instance.collection_config,
            )
            self._conn = await self.plugin.connect(cfg, secret)
        return self._conn

    async def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                await conn.close()
            except Exception:
                log.warning("connection_close_failed", instance_id=str(self.instance.id))

    async def run_group(self, group: MetricGroup) -> list[ProbeResult]:
        async with self._lock:
            now = utcnow()
            iid = self.instance.id
            ctx = ProbeContext(
                instance_id=iid,
                now=now,
                statement_timeout_s=self.defaults.probe_timeout_s,
                options=self._options(),
            )
            try:
                conn = await asyncio.wait_for(
                    self._connection(), timeout=self.defaults.connect_timeout_s
                )
            except Exception as exc:
                # The message can hold connection details, so only the type is logged.
                log.warning("connect_failed", instance_id=str(iid), error=type(exc).__name__)
                await self.close()
                results = [ProbeResult(ok=False, error=f"connect: {type(exc).__name__}")]
                if group is MetricGroup.HEALTH:
                    await self._record_health(ctx, ok=False)
                self.last_run[str(iid)] = now
                return results

            results = []
            for probe in self.probes[group]:
                result = await run_probe(probe, conn, ctx, self.defaults.probe_timeout_s)
                results.append(result)
                if result.gap:
                    self.gaps[group.value] = result.gap
                else:
                    self.gaps.pop(group.value, None)
                if not result.ok:
                    await self.close()  # a timed-out or failed session is not reused
                await self._write(result.items)
                if group is MetricGroup.HEALTH:
                    await self._record_health(ctx, ok=result.ok)
                if not result.ok:
                    break
            self.last_run[str(iid)] = now
            return results

    async def _record_health(self, ctx: ProbeContext, *, ok: bool) -> None:
        iid = self.instance.id
        was_down = self.availability.is_down(iid)
        down = self.availability.record(iid, ok=ok)
        if ok:
            return
        samples = [
            Sample(
                time=ctx.now,
                instance_id=iid,
                metric="health_probe_failures",
                value=float(self.availability.failures(iid)),
            )
        ]
        if down:
            samples.append(Sample(time=ctx.now, instance_id=iid, metric="up", value=0.0))
        await self._write(list(samples))
        if down and not was_down:
            await self.on_down(self.instance)

    async def _write(self, items: list[Sample | Snapshot]) -> None:
        samples: list[Sample] = []
        for item in items:
            if isinstance(item, Snapshot):
                await self._safe(self.store.write_snapshot(item))
                continue
            samples.append(item)
            d = self.metric_defs.get(item.metric)
            if d is not None and d.kind == "counter" and d.rate_metric:
                rate = self.rates.rate(
                    item.instance_id, item.metric, item.time, item.value, item.labels
                )
                if rate is not None:
                    samples.append(
                        Sample(
                            time=item.time,
                            instance_id=item.instance_id,
                            metric=d.rate_metric,
                            value=rate,
                            labels=item.labels,
                        )
                    )
        if samples:
            await self._safe(self.store.write_samples(samples))

    async def _safe(self, op: Awaitable[None]) -> None:
        try:
            await op
        except Exception as exc:
            log.error("store_write_failed", instance_id=str(self.instance.id), error=repr(exc))


class CollectionService:
    """Keeps one InstanceCollector per enabled instance and schedules its metric groups."""

    def __init__(
        self,
        instances: InstanceRepository,
        plugins: PluginRegistry,
        secrets: SecretResolver,
        store: MetricStore,
        defaults: CollectionDefaults,
        retention: RetentionSettings,
        *,
        scheduler: CollectionScheduler | None = None,
        last_run: MutableMapping[str, datetime] | None = None,
        on_down: DownHandler = _log_down,
    ) -> None:
        self.instances = instances
        self.plugins = plugins
        self.secrets = secrets
        self.store = store
        self.defaults = defaults
        self.retention = retention
        self.scheduler = scheduler
        self.last_run: MutableMapping[str, datetime] = last_run if last_run is not None else {}
        self.on_down = on_down
        self.availability = AvailabilityTracker(defaults.down_after_failures)
        self.rates = CounterRate()
        self.collectors: dict[UUID, InstanceCollector] = {}

    async def sync(self) -> None:
        """Start collecting new enabled instances; stop disabled or removed ones (FR-INV-004)."""
        wanted = {i.id: i for i in self.instances.list()}
        for iid in list(self.collectors):
            if iid not in wanted:
                await self.remove(iid)
        for iid, instance in wanted.items():
            if iid in self.collectors:
                self.collectors[iid].instance = instance
                continue
            try:
                plugin = self.plugins.engine(instance.engine.value)
            except LookupError:
                log.warning("no_plugin_for_instance", instance_id=str(iid), engine=instance.engine)
                continue
            collector = InstanceCollector(
                instance,
                plugin,
                self.secrets,
                self.store,
                self.rates,
                self.availability,
                self.defaults,
                self.retention,
                self.on_down,
                self.last_run,
            )
            self.collectors[iid] = collector
            if self.scheduler is not None:
                for group in collector.groups:
                    self.scheduler.schedule(
                        iid, group, _job(collector, group), instance.collection_config
                    )

    async def remove(self, instance_id: UUID) -> None:
        collector = self.collectors.pop(instance_id, None)
        if self.scheduler is not None:
            self.scheduler.unschedule_instance(instance_id)
        if collector is not None:
            await collector.close()
        self.last_run.pop(str(instance_id), None)

    async def collect(self, instance_id: UUID, group: MetricGroup) -> list[ProbeResult]:
        """Run one group for one instance now (used by the scheduler and by tests)."""
        return await self.collectors[instance_id].run_group(group)

    def start(self) -> None:
        if self.scheduler is None:
            raise RuntimeError("CollectionService needs a scheduler to start")
        self.scheduler.schedule_every("inventory-sync", self.defaults.sync_interval_s, self.sync)
        self.scheduler.start()

    async def shutdown(self) -> None:
        if self.scheduler is not None:
            self.scheduler.shutdown()
        for iid in list(self.collectors):
            await self.remove(iid)


def _job(collector: InstanceCollector, group: MetricGroup) -> Callable[[], Awaitable[None]]:
    async def job() -> None:
        await collector.run_group(group)

    return job
