"""Metric storage behind one interface (ADR 0002).

The default backend is PostgreSQL 18 with TimescaleDB (storage/pg_store.py, schema in
storage/migrations). InMemoryMetricStore backs dev runs and unit tests.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Protocol
from uuid import UUID

from dbsentinel.domain.models import Sample, Snapshot
from dbsentinel.domain.series import (
    MetricPoint,
    SeriesData,
    SeriesResult,
    SeriesSource,
    bucket_start,
)


class MetricStore(Protocol):
    async def write_samples(self, samples: list[Sample]) -> None: ...

    async def write_snapshot(self, snapshot: Snapshot) -> None: ...

    async def query(
        self, instance_id: UUID, metrics: list[str], start: datetime, end: datetime
    ) -> list[Sample]: ...

    async def latest(self, instance_id: UUID) -> dict[str, float]:
        """Newest instance-level value per metric. Labelled samples (per table, per replica)
        are left out, so they never stand in for the instance-level figure (FR-COL-006)."""
        ...

    async def latest_snapshot(
        self, instance_id: UUID, kind: str, at: datetime | None = None
    ) -> Snapshot | None:
        """Newest snapshot of a kind, written at or before `at` when given (FR-API-004)."""
        ...

    async def series(
        self,
        instance_id: UUID,
        metrics: list[str],
        start: datetime,
        end: datetime,
        step_s: int,
        *,
        labelled: bool = False,
    ) -> SeriesResult:
        """Bucketed avg, min, max and count per metric and label set (FR-API-003, ADR 0014).
        Empty buckets are left out; metrics with no data are left out too."""
        ...


def bucket_samples(samples: list[Sample], step_s: int) -> list[SeriesData]:
    """Raw samples to UTC-aligned buckets, one series per metric and label set."""
    groups: dict[tuple[str, tuple[tuple[str, str], ...]], dict[datetime, list[float]]] = (
        defaultdict(lambda: defaultdict(list))
    )
    for s in samples:
        key = (s.metric, tuple(sorted(s.labels.items())))
        groups[key][bucket_start(s.time, step_s)].append(s.value)
    out = []
    for (metric, labels), buckets in sorted(groups.items()):
        points = [
            MetricPoint(time=t, avg=sum(v) / len(v), min=min(v), max=max(v), count=len(v))
            for t, v in sorted(buckets.items())
        ]
        out.append(SeriesData(metric=metric, labels=dict(labels), points=points))
    return out


class InMemoryMetricStore:
    def __init__(self) -> None:
        self._samples: dict[UUID, list[Sample]] = defaultdict(list)
        self._snapshots: dict[UUID, list[Snapshot]] = defaultdict(list)

    async def write_samples(self, samples: list[Sample]) -> None:
        for s in samples:
            self._samples[s.instance_id].append(s)

    async def write_snapshot(self, snapshot: Snapshot) -> None:
        self._snapshots[snapshot.instance_id].append(snapshot)

    async def query(
        self, instance_id: UUID, metrics: list[str], start: datetime, end: datetime
    ) -> list[Sample]:
        return [
            s for s in self._samples[instance_id] if s.metric in metrics and start <= s.time <= end
        ]

    async def latest(self, instance_id: UUID) -> dict[str, float]:
        out: dict[str, tuple[datetime, float]] = {}
        for s in self._samples[instance_id]:
            if s.labels:
                continue
            if s.metric not in out or s.time >= out[s.metric][0]:
                out[s.metric] = (s.time, s.value)
        return {k: v for k, (_, v) in out.items()}

    async def latest_snapshot(
        self, instance_id: UUID, kind: str, at: datetime | None = None
    ) -> Snapshot | None:
        found = [
            s
            for s in self._snapshots[instance_id]
            if s.kind == kind and (at is None or s.time <= at)
        ]
        return max(found, key=lambda s: s.time) if found else None

    async def series(
        self,
        instance_id: UUID,
        metrics: list[str],
        start: datetime,
        end: datetime,
        step_s: int,
        *,
        labelled: bool = False,
    ) -> SeriesResult:
        samples = [
            s
            for s in await self.query(instance_id, metrics, start, end)
            if labelled or not s.labels
        ]
        return SeriesResult(source=SeriesSource.RAW, series=bucket_samples(samples, step_s))


class CounterRate:
    """Turns cumulative counters into per-second rates at write time.

    A counter reset (server restart) produces a gap, not a negative rate (Metrics catalog).
    """

    def __init__(self) -> None:
        self._last: dict[tuple[UUID, str, frozenset[tuple[str, str]]], tuple[datetime, float]] = {}

    def rate(
        self,
        instance_id: UUID,
        metric: str,
        time: datetime,
        value: float,
        labels: dict[str, str] | None = None,
    ) -> float | None:
        key = (instance_id, metric, frozenset((labels or {}).items()))
        prev = self._last.get(key)
        self._last[key] = (time, value)
        if prev is None:
            return None
        dt = (time - prev[0]).total_seconds()
        if dt <= 0 or value < prev[1]:
            return None
        return (value - prev[1]) / dt
