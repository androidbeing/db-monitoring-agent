"""Assigns collection jobs per instance and metric group (FR-COL-001, ADR 0004).

Dev mode runs APScheduler in-process. With several workers, a lease table in the agent
store decides which worker owns an instance (not built yet; see specs/features/002).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from dbsentinel.core.config import CollectionDefaults
from dbsentinel.domain.models import MetricGroup, utcnow

GROUP_TIER: dict[MetricGroup, str] = {
    MetricGroup.HEALTH: "health",
    MetricGroup.REPLICATION: "health",
    MetricGroup.CONNECTIONS: "performance",
    MetricGroup.THROUGHPUT: "performance",
    MetricGroup.LATENCY: "performance",
    MetricGroup.QUERIES: "performance",
    MetricGroup.LOCKS: "performance",
    MetricGroup.CACHE_IO: "performance",
    MetricGroup.ERRORS: "performance",
    MetricGroup.CAPACITY: "capacity",
    MetricGroup.MAINTENANCE: "inventory",
}


def interval_for(
    group: MetricGroup, defaults: CollectionDefaults, overrides: dict[str, Any] | None = None
) -> int:
    """Interval in seconds for a group; a per-instance override wins over the default."""
    tier = GROUP_TIER[group]
    if overrides and f"{group.value}_interval_s" in overrides:
        return int(overrides[f"{group.value}_interval_s"])
    if overrides and f"{tier}_interval_s" in overrides:
        return int(overrides[f"{tier}_interval_s"])
    return int(getattr(defaults, f"{tier}_interval_s"))


class CollectionScheduler:
    def __init__(self, defaults: CollectionDefaults) -> None:
        self.defaults = defaults
        self._scheduler = AsyncIOScheduler()

    def schedule(
        self,
        instance_id: UUID,
        group: MetricGroup,
        job: Callable[[], Awaitable[None]],
        overrides: dict[str, Any] | None = None,
    ) -> str:
        job_id = f"{instance_id}:{group.value}"
        self._scheduler.add_job(
            job,
            "interval",
            seconds=interval_for(group, self.defaults, overrides),
            id=job_id,
            replace_existing=True,
            max_instances=1,  # a cycle that overruns is skipped, not stacked (FR-COL-005)
            coalesce=True,
        )
        return job_id

    def schedule_every(self, job_id: str, seconds: int, job: Callable[[], Awaitable[None]]) -> str:
        self._scheduler.add_job(
            job,
            "interval",
            seconds=seconds,
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=utcnow(),
        )
        return job_id

    def unschedule_instance(self, instance_id: UUID) -> None:
        """FR-INV-004: disabled instances stop being collected."""
        for job in self._scheduler.get_jobs():
            if job.id.startswith(f"{instance_id}:"):
                job.remove()

    def start(self) -> None:
        self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
