"""Agent store on PostgreSQL 18 + TimescaleDB (FR-COL-006). CI starts a TimescaleDB service.

Set DBSENTINEL_TEST_STORE_DSN to run locally. With DBSENTINEL_TEST_EXPECT_TIMESCALE=1 (CI) the
tests also check that sample and snapshot are hypertables.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from dbsentinel.domain.models import Sample, Snapshot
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
