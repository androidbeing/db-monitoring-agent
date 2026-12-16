"""Metric storage behind one interface (ADR 0002).

The default backend is PostgreSQL 18 with TimescaleDB (schema in storage/migrations).
InMemoryMetricStore backs dev runs and unit tests until the Timescale store lands.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Protocol
from uuid import UUID

from dbsentinel.domain.models import Sample, Snapshot


class MetricStore(Protocol):
    async def write_samples(self, samples: list[Sample]) -> None: ...

    async def write_snapshot(self, snapshot: Snapshot) -> None: ...

    async def query(
        self, instance_id: UUID, metrics: list[str], start: datetime, end: datetime
    ) -> list[Sample]: ...

    async def latest(self, instance_id: UUID) -> dict[str, float]: ...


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
            if s.metric not in out or s.time >= out[s.metric][0]:
                out[s.metric] = (s.time, s.value)
        return {k: v for k, (_, v) in out.items()}


class CounterRate:
    """Turns cumulative counters into per-second rates at write time.

    A counter reset (server restart) produces a gap, not a negative rate (Metrics catalog).
    """

    def __init__(self) -> None:
        self._last: dict[tuple[UUID, str], tuple[datetime, float]] = {}

    def rate(self, instance_id: UUID, metric: str, time: datetime, value: float) -> float | None:
        key = (instance_id, metric)
        prev = self._last.get(key)
        self._last[key] = (time, value)
        if prev is None:
            return None
        dt = (time - prev[0]).total_seconds()
        if dt <= 0 or value < prev[1]:
            return None
        return (value - prev[1]) / dt
