"""Agent store on PostgreSQL 18 + TimescaleDB (FR-COL-006). CI starts a TimescaleDB service.

Set DBSENTINEL_TEST_STORE_DSN to run locally. With DBSENTINEL_TEST_EXPECT_TIMESCALE=1 (CI) the
tests also check that sample and snapshot are hypertables.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from dbsentinel.domain.models import Sample, Snapshot
from dbsentinel.storage.metric_store import InMemoryMetricStore
from dbsentinel.storage.pg_store import PostgresMetricStore, apply_migrations, migration_files

STORE_DSN = os.environ.get("DBSENTINEL_TEST_STORE_DSN")
EXPECT_TIMESCALE = os.environ.get("DBSENTINEL_TEST_EXPECT_TIMESCALE") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not STORE_DSN, reason="DBSENTINEL_TEST_STORE_DSN is not set"),
]


@pytest.fixture
async def store() -> AsyncIterator[PostgresMetricStore]:
    s = await PostgresMetricStore.connect(STORE_DSN or "")
    try:
        yield s
    finally:
        await s.close()


@pytest.mark.fr("FR-COL-006")
async def test_fr_col_006_migrations_are_recorded_and_idempotent(
    store: PostgresMetricStore,
) -> None:
    conn: Any = await asyncpg.connect(STORE_DSN)
    try:
        assert await apply_migrations(conn) == [], "already applied by connect()"
        applied = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migration")}
        assert "0001_init.sql" in applied
        names = [n for n, _ in migration_files()]
        assert names == sorted(names)
        if EXPECT_TIMESCALE:
            assert "0002_timescale.sql" in applied
            hypertables = {
                r["hypertable_name"]
                for r in await conn.fetch(
                    "SELECT hypertable_name FROM timescaledb_information.hypertables"
                )
            }
            assert {"sample", "snapshot"} <= hypertables
            assert "0003_rollups_timescale.sql" in applied
            views = {
                r["view_name"]
                for r in await conn.fetch(
                    "SELECT view_name FROM timescaledb_information.continuous_aggregates"
                )
            }
            assert {"sample_rollup_5m", "sample_rollup_1h"} <= views
    finally:
        await conn.close()


@pytest.mark.fr("FR-COL-006")
async def test_fr_col_006_samples_and_snapshots_round_trip(store: PostgresMetricStore) -> None:
    iid = uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    earlier = now - timedelta(minutes=1)
    await store.write_samples(
        [
            Sample(time=earlier, instance_id=iid, metric="up", value=1.0),
            Sample(time=now, instance_id=iid, metric="up", value=0.0),
            Sample(time=now, instance_id=iid, metric="bloat_ratio", value=0.2),
            Sample(
                time=now,
                instance_id=iid,
                metric="bloat_ratio",
                value=0.9,
                labels={"table": "public.orders"},
            ),
        ]
    )
    await store.write_snapshot(
        Snapshot(time=now, instance_id=iid, kind="top_queries", payload={"queries": [{"n": 1}]})
    )

    assert await store.latest(iid) == {"up": 0.0, "bloat_ratio": 0.2}
    rows = await store.query(iid, ["up", "bloat_ratio"], earlier, now)
    assert [(r.metric, r.value) for r in rows if r.metric == "up"] == [("up", 1.0), ("up", 0.0)]
    assert {"table": "public.orders"} in [r.labels for r in rows]
    snap = await store.latest_snapshot(iid, "top_queries")
    assert snap is not None and snap.payload == {"queries": [{"n": 1}]}
    assert await store.latest_snapshot(iid, "blocking_chain") is None
    assert await store.latest(uuid4()) == {}


def _points(result: Any) -> dict[tuple[str, str], list[tuple[datetime, float, float, float, int]]]:
    return {
        (s.metric, json.dumps(s.labels, sort_keys=True)): [
            (p.time, round(p.avg, 6), p.min, p.max, p.count) for p in s.points
        ]
        for s in result.series
    }


async def _refresh_rollups(start: datetime, end: datetime) -> None:
    """Materialise both rollups for a window, as their refresh policies would."""
    conn: Any = await asyncpg.connect(STORE_DSN)
    try:
        for view in ("sample_rollup_5m", "sample_rollup_1h"):
            await conn.execute(
                "CALL refresh_continuous_aggregate($1::regclass, $2::timestamptz, $3::timestamptz)",
                view,
                start,
                end,
            )
    finally:
        await conn.close()


@pytest.mark.fr("FR-API-003")
async def test_fr_api_003_raw_and_rollup_series_agree(store: PostgresMetricStore) -> None:
    """Every step gives the same buckets from raw samples and from the rollups (ADR 0014)."""
    iid = uuid4()
    now = datetime.now(UTC)
    base = (now - timedelta(hours=4)).replace(minute=0, second=0, microsecond=0)
    samples = [
        Sample(time=base + timedelta(minutes=m), instance_id=iid, metric="up", value=m % 3)
        for m in range(0, 180, 2)
    ] + [
        Sample(
            time=base + timedelta(minutes=10),
            instance_id=iid,
            metric="bloat_ratio",
            value=0.5,
            labels={"table": "public.orders"},
        )
    ]
    await store.write_samples(samples)
    start, end = base, base + timedelta(hours=3)
    memory = InMemoryMetricStore()
    await memory.write_samples(samples)
    assert store.rollups is EXPECT_TIMESCALE
    if EXPECT_TIMESCALE:
        # Back-dated samples land in the materialised part, so refresh as the policies would.
        await _refresh_rollups(start - timedelta(hours=1), end)

    for step, source in ((60, "raw"), (300, "rollup_5m"), (900, "rollup_5m"), (3600, "rollup_1h")):
        got = await store.series(iid, ["up", "bloat_ratio"], start, end, step)
        assert got.source.value == (source if EXPECT_TIMESCALE else "raw"), step
        want = await memory.series(iid, ["up", "bloat_ratio"], start, end, step)
        assert _points(got) == _points(want), step
        assert ("bloat_ratio", '{"table": "public.orders"}') not in _points(got)
    labelled = await store.series(iid, ["bloat_ratio"], start, end, 3600, labelled=True)
    assert [s.labels for s in labelled.series] == [{"table": "public.orders"}]
    hourly = _points(await store.series(iid, ["up"], start, end, 3600))[("up", "{}")]
    assert [(t, n) for t, *_, n in hourly] == [(base + timedelta(hours=h), 30) for h in range(3)]


@pytest.mark.fr("FR-API-003")
async def test_fr_api_003_rollups_include_samples_not_yet_materialised(
    store: PostgresMetricStore,
) -> None:
    """Real-time aggregation: the newest samples show before any refresh runs."""
    iid = uuid4()
    now = datetime.now(UTC)
    fresh = [
        Sample(time=now - timedelta(seconds=s), instance_id=iid, metric="up", value=1.0)
        for s in (90, 30)
    ]
    await store.write_samples(fresh)
    memory = InMemoryMetricStore()
    await memory.write_samples(fresh)
    for step, span in ((300, timedelta(minutes=10)), (3600, timedelta(hours=2))):
        got = await store.series(iid, ["up"], now - span, now, step)
        want = await memory.series(iid, ["up"], now - span, now, step)
        assert _points(got) == _points(want), step
        assert sum(p.count for p in got.series[0].points) == 2


@pytest.mark.fr("FR-API-004")
async def test_fr_api_004_snapshot_at_a_time(store: PostgresMetricStore) -> None:
    iid = uuid4()
    now = datetime.now(UTC).replace(microsecond=0)
    for minutes in (10, 5):
        await store.write_snapshot(
            Snapshot(
                time=now - timedelta(minutes=minutes),
                instance_id=iid,
                kind="sessions",
                payload={"total": minutes, "sessions": []},
            )
        )
    newest = await store.latest_snapshot(iid, "sessions")
    assert newest is not None and newest.payload["total"] == 5
    older = await store.latest_snapshot(iid, "sessions", now - timedelta(minutes=7))
    assert older is not None and older.payload["total"] == 10
    assert await store.latest_snapshot(iid, "sessions", now - timedelta(minutes=20)) is None
