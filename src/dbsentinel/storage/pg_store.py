"""Metric store on the agent store: PostgreSQL 18 with TimescaleDB (ADR 0002, FR-COL-006).

Needs the `store` extra (asyncpg). Migrations in storage/migrations run in file order and are
recorded in schema_migration. Files named *_timescale.sql run only when the timescaledb
extension is available; without it the store still works on plain PostgreSQL (tests and dev),
with no compression or retention policies.
"""

from __future__ import annotations

import json
from datetime import datetime
from importlib import resources
from typing import Any
from uuid import UUID

import asyncpg
import structlog

from dbsentinel.domain.models import Sample, Snapshot
from dbsentinel.domain.series import (
    ROLLUP_WIDTH_S,
    MetricPoint,
    SeriesData,
    SeriesResult,
    SeriesSource,
    source_for,
)

log = structlog.get_logger(__name__)

MIGRATIONS_PACKAGE = "dbsentinel.storage.migrations"

_MIGRATION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migration (
    name text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


def migration_files() -> list[tuple[str, str]]:
    folder = resources.files(MIGRATIONS_PACKAGE)
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    return [(f.name, f.read_text(encoding="utf-8")) for f in files]


async def apply_migrations(conn: Any) -> list[str]:
    """Apply pending migrations, each in its own transaction. Returns the names applied."""
    await conn.execute(_MIGRATION_TABLE_SQL)
    done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migration")}
    timescale = bool(
        await conn.fetchval(
            "SELECT count(*) FROM pg_available_extensions WHERE name = 'timescaledb'"
        )
    )
    applied = []
    for name, body in migration_files():
        if name in done:
            continue
        if name.endswith("_timescale.sql") and not timescale:
            log.warning("store_without_timescaledb", migration=name)
            continue
        async with conn.transaction():
            await conn.execute(body)
            await conn.execute("INSERT INTO schema_migration (name) VALUES ($1)", name)
        applied.append(name)
    return applied


_ORIGIN = "TIMESTAMPTZ '2000-01-01 00:00:00+00'"
_RAW_SERIES_SQL = """
SELECT metric, labels::text AS labels,
       date_bin(make_interval(secs => $5), time, TIMESTAMPTZ '2000-01-01 00:00:00+00') AS bucket,
       avg(value) AS avg, min(value) AS min, max(value) AS max, count(*) AS count
FROM sample
WHERE instance_id = $1 AND metric = ANY($2::text[]) AND time >= $3 AND time <= $4
  AND ($6 OR labels = '{}'::jsonb)
GROUP BY metric, labels, 3
ORDER BY metric, labels::text, 3
"""
_ROLLUP_VIEWS = {
    SeriesSource.ROLLUP_5M: "sample_rollup_5m",
    SeriesSource.ROLLUP_1H: "sample_rollup_1h",
}


def _rollup_series_sql(view: str) -> str:
    """Coarser buckets from a rollup: exact average from sum and count (ADR 0014)."""
    if view not in _ROLLUP_VIEWS.values():
        raise ValueError(f"unknown rollup view {view!r}")
    return f"""
SELECT metric, labels::text AS labels,
       date_bin(make_interval(secs => $5), bucket, {_ORIGIN}) AS bucket,
       sum(sum) / sum(count) AS avg, min(min) AS min, max(max) AS max, sum(count) AS count
FROM {view}
WHERE instance_id = $1 AND metric = ANY($2::text[])
  AND bucket > $3::timestamptz - make_interval(secs => $7) AND bucket <= $4::timestamptz
  AND ($6 OR labels = '{{}}'::jsonb)
GROUP BY metric, labels, 3
ORDER BY metric, labels::text, 3
"""  # noqa: S608  # view comes from the fixed _ROLLUP_VIEWS map, not from input


class PostgresMetricStore:
    """MetricStore backed by the agent store's sample and snapshot tables.

    rollups is true when the TimescaleDB rollups from 0003_rollups_timescale.sql exist; without
    them every step reads raw samples.
    """

    def __init__(self, pool: Any, *, rollups: bool = False) -> None:
        self._pool = pool
        self.rollups = rollups

    @classmethod
    async def connect(cls, dsn: str, *, migrate: bool = True) -> PostgresMetricStore:
        pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=4)
        if migrate:
            async with pool.acquire() as conn:
                applied = await apply_migrations(conn)
            if applied:
                log.info("store_migrated", applied=applied)
        async with pool.acquire() as conn:
            rollups = bool(
                await conn.fetchval("SELECT to_regclass('sample_rollup_5m') IS NOT NULL")
            )
        return cls(pool, rollups=rollups)

    async def close(self) -> None:
        await self._pool.close()

    async def write_samples(self, samples: list[Sample]) -> None:
        if not samples:
            return
        records = [
            (s.time, s.instance_id, s.metric, s.value, json.dumps(s.labels, sort_keys=True))
            for s in samples
        ]
        async with self._pool.acquire() as conn:
            await conn.executemany(
                "INSERT INTO sample (time, instance_id, metric, value, labels) "
                "VALUES ($1, $2, $3, $4, $5::jsonb)",
                records,
            )

    async def write_snapshot(self, snapshot: Snapshot) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO snapshot (time, instance_id, kind, payload) "
                "VALUES ($1, $2, $3, $4::jsonb)",
                snapshot.time,
                snapshot.instance_id,
                snapshot.kind,
                json.dumps(snapshot.payload),
            )

    async def query(
        self, instance_id: UUID, metrics: list[str], start: datetime, end: datetime
    ) -> list[Sample]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT time, instance_id, metric, value, labels::text AS labels FROM sample "
                "WHERE instance_id = $1 AND metric = ANY($2::text[]) "
                "AND time BETWEEN $3 AND $4 ORDER BY time",
                instance_id,
                metrics,
                start,
                end,
            )
        return [
            Sample(
                time=r["time"],
                instance_id=r["instance_id"],
                metric=r["metric"],
                value=r["value"],
                labels=json.loads(r["labels"]),
            )
            for r in rows
        ]

    async def latest(self, instance_id: UUID) -> dict[str, float]:
        """Newest instance-level (unlabelled) value per metric over the last day."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT DISTINCT ON (metric) metric, value FROM sample "
                "WHERE instance_id = $1 AND labels = '{}'::jsonb "
                "AND time > now() - interval '1 day' "
                "ORDER BY metric, time DESC",
                instance_id,
            )
        return {r["metric"]: r["value"] for r in rows}

    async def latest_snapshot(
        self, instance_id: UUID, kind: str, at: datetime | None = None
    ) -> Snapshot | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT time, instance_id, kind, payload::text AS payload FROM snapshot "
                "WHERE instance_id = $1 AND kind = $2 "
                "AND ($3::timestamptz IS NULL OR time <= $3) "
                "ORDER BY time DESC LIMIT 1",
                instance_id,
                kind,
                at,
            )
        if row is None:
            return None
        return Snapshot(
            time=row["time"],
            instance_id=row["instance_id"],
            kind=row["kind"],
            payload=json.loads(row["payload"]),
        )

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
        source = source_for(step_s, rollups=self.rollups)
        args: list[Any] = [instance_id, metrics, start, end, float(step_s), labelled]
        if source is SeriesSource.RAW:
            query = _RAW_SERIES_SQL
        else:
            query = _rollup_series_sql(_ROLLUP_VIEWS[source])
            args.append(float(ROLLUP_WIDTH_S[source]))
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(query, *args)
        series: dict[tuple[str, str], SeriesData] = {}
        for r in rows:
            key = (r["metric"], r["labels"])
            if key not in series:
                series[key] = SeriesData(metric=r["metric"], labels=json.loads(r["labels"]))
            series[key].points.append(
                MetricPoint(
                    time=r["bucket"],
                    avg=float(r["avg"]),
                    min=float(r["min"]),
                    max=float(r["max"]),
                    count=int(r["count"]),
                )
            )
        return SeriesResult(source=source, series=list(series.values()))
