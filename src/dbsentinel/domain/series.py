"""Metric time series for charts (FR-API-003, ADR 0014).

Steps come from a fixed ladder and buckets are aligned to UTC from 2000-01-01, so the same range
always gives the same buckets. The step decides whether raw samples or a rollup are read.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from dbsentinel.domain.models import MetricGroup

STEPS_S: tuple[int, ...] = (60, 300, 900, 3600, 21600, 86400)
DEFAULT_MAX_BUCKETS = 720
MAX_BUCKETS = 2000
MAX_RANGE = timedelta(days=90)
MAX_NAMES = 50
DEFAULT_RANGE = timedelta(hours=1)
BUCKET_ORIGIN = datetime(2000, 1, 1, tzinfo=UTC)


class SeriesSource(StrEnum):
    RAW = "raw"
    ROLLUP_5M = "rollup_5m"
    ROLLUP_1H = "rollup_1h"


ROLLUP_WIDTH_S: dict[SeriesSource, int] = {
    SeriesSource.ROLLUP_5M: 300,
    SeriesSource.ROLLUP_1H: 3600,
}


def bucket_count(start: datetime, end: datetime, step_s: int) -> int:
    return max(1, math.ceil((end - start).total_seconds() / step_s))


def default_step(start: datetime, end: datetime) -> int:
    """The smallest step on the ladder that gives at most 720 buckets."""
    for step in STEPS_S:
        if bucket_count(start, end, step) <= DEFAULT_MAX_BUCKETS:
            return step
    return STEPS_S[-1]


def source_for(step_s: int, *, rollups: bool) -> SeriesSource:
    if not rollups or step_s < ROLLUP_WIDTH_S[SeriesSource.ROLLUP_5M]:
        return SeriesSource.RAW
    if step_s < ROLLUP_WIDTH_S[SeriesSource.ROLLUP_1H]:
        return SeriesSource.ROLLUP_5M
    return SeriesSource.ROLLUP_1H


def bucket_start(time: datetime, step_s: int) -> datetime:
    """Same alignment as date_bin(step, time, '2000-01-01 00:00:00+00') in PostgreSQL."""
    offset = (time - BUCKET_ORIGIN).total_seconds()
    return BUCKET_ORIGIN + timedelta(seconds=math.floor(offset / step_s) * step_s)


class MetricPoint(BaseModel):
    time: datetime = Field(description="Start of the bucket, UTC")
    avg: float
    min: float
    max: float
    count: int = Field(ge=1, description="Raw samples behind the bucket")


class SeriesData(BaseModel):
    metric: str
    labels: dict[str, str] = Field(default_factory=dict)
    points: list[MetricPoint] = Field(default_factory=list)


class SeriesResult(BaseModel):
    source: SeriesSource
    series: list[SeriesData]


class MetricSeries(SeriesData):
    unit: str | None = None
    group: MetricGroup | None = None


class MetricSeriesResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    instance_id: UUID
    from_: datetime = Field(alias="from")
    to: datetime
    step_s: int
    source: SeriesSource
    series: list[MetricSeries]


class MetricCatalogEntry(BaseModel):
    name: str
    group: MetricGroup
    unit: str
    kind: str = Field(description="gauge, counter or list")
    source: str = Field(description="Engine view or function the value comes from")
    engines: list[str]


class SnapshotKind(StrEnum):
    TOP_QUERIES = "top_queries"
    SESSIONS = "sessions"
    BLOCKING_CHAIN = "blocking_chain"
    UNUSED_INDEXES = "unused_indexes"
