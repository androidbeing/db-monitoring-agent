"""Default anomaly detector: hour-of-week median and MAD (FR-AGT-001, ADR 0006)."""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Protocol

MIN_HISTORY = timedelta(days=7)


def hour_of_week(t: datetime) -> int:
    return t.weekday() * 24 + t.hour


class AnomalyDetector(Protocol):
    def is_anomalous(self, recent: list[tuple[datetime, float]]) -> bool: ...


class MadBaselineDetector:
    """Anomalous when k MADs from the bucket median for `consecutive` samples in a row."""

    def __init__(
        self, history: Iterable[tuple[datetime, float]], k: float = 4.0, consecutive: int = 3
    ) -> None:
        self.k = k
        self.consecutive = consecutive
        points = sorted(history)
        self.ready = bool(points) and points[-1][0] - points[0][0] >= MIN_HISTORY
        buckets: dict[int, list[float]] = defaultdict(list)
        for t, v in points:
            buckets[hour_of_week(t)].append(v)
        self.baseline: dict[int, tuple[float, float]] = {}
        for bucket, values in buckets.items():
            median = statistics.median(values)
            mad = statistics.median(abs(v - median) for v in values)
            self.baseline[bucket] = (median, mad)

    def _outside(self, t: datetime, v: float) -> bool:
        if hour_of_week(t) not in self.baseline:
            return False
        median, mad = self.baseline[hour_of_week(t)]
        spread = mad if mad > 0 else max(abs(median) * 0.01, 1e-9)
        return abs(v - median) > self.k * spread

    def is_anomalous(self, recent: list[tuple[datetime, float]]) -> bool:
        if not self.ready or len(recent) < self.consecutive:
            return False
        return all(self._outside(t, v) for t, v in recent[-self.consecutive :])
