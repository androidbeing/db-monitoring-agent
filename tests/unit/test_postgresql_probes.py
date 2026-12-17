"""PostgreSQL probes against a scripted connection: FR-COL-007 to FR-COL-011, 013, 014."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from dbsentinel.domain.models import Sample, Snapshot
from dbsentinel.plugins.protocols import CapabilityGap, ProbeContext
from dbsentinel_postgresql import probes, sql

Answer = Any | Callable[..., Any]


class FakeConn:
    """Answers each query in sql.py with a scripted value and records what ran."""

    def __init__(self, answers: dict[str, Answer]) -> None:
        self.answers = answers
        self.ran: list[str] = []

    def _answer(self, query: str, *args: Any) -> Any:
        name = next(n for n, q in sql.ALL_QUERIES.items() if q == query)
        self.ran.append(name)
        value = self.answers[name]
        return value(*args) if callable(value) else value

    async def fetchval(self, query: str, *args: Any) -> Any:
        return self._answer(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> Any:
        return self._answer(query, *args)

    async def fetch(self, query: str, *args: Any) -> Any:
        return self._answer(query, *args)


def ctx(**options: Any) -> ProbeContext:
    return ProbeContext(
        instance_id=uuid4(), now=datetime.now(UTC), statement_timeout_s=5, options=options
    )


def samples(items: list[Sample | Snapshot]) -> dict[str, float]:
    return {s.metric: s.value for s in items if isinstance(s, Sample) and not s.labels}


def labelled(items: list[Sample | Snapshot], metric: str) -> dict[str, float]:
    return {
        next(iter(s.labels.values())): s.value
        for s in items
        if isinstance(s, Sample) and s.metric == metric and s.labels
    }


def snapshot(items: list[Sample | Snapshot], kind: str) -> dict[str, Any]:
    return next(s.payload for s in items if isinstance(s, Snapshot) and s.kind == kind)


@pytest.mark.fr("FR-COL-007")
async def test_fr_col_007_connections_include_longest_transaction() -> None:
    conn = FakeConn(
        {
            "CONNECTIONS_SQL": {
                "active": 3,
                "idle": 5,
                "idle_in_txn": 1,
                "longest_txn_s": 42.5,
                "max_conn": 100,
            },
            "SESSIONS_SQL": [],
        }
    )
    got = samples(await probes.ConnectionsProbe().collect(conn, ctx()))
    assert got == {
        "connections_active": 3.0,
        "connections_idle": 5.0,
        "connections_max": 100.0,
        "idle_in_txn_count": 1.0,
        "longest_txn_s": 42.5,
        "connections_used_pct": 8.0,
    }


@pytest.mark.fr("FR-COL-015")
async def test_fr_col_015_sessions_snapshot_without_text_or_address() -> None:
    limits: list[int] = []

    def sessions(limit: int) -> list[dict[str, Any]]:
        limits.append(limit)
        return [
            {
                "pid": 4242,
                "user_name": "orders_app",
                "application_name": "checkout",
                "state": "active",
                "wait_event_type": "Lock",
                "wait_event": "transactionid",
                "query_age_s": 12.34567,
                "xact_age_s": 30.0,
                "query_id": -8123,
                "total": 37,
            },
            {
                "pid": 4243,
                "user_name": "orders_app",
                "application_name": "",
                "state": "idle in transaction",
                "wait_event_type": "Client",
                "wait_event": "ClientRead",
                "query_age_s": None,
                "xact_age_s": None,
                "query_id": None,
                "total": 37,
            },
        ]

    conn = FakeConn(
        {
            "CONNECTIONS_SQL": {
                "active": 1,
                "idle": 0,
                "idle_in_txn": 1,
                "longest_txn_s": 30.0,
                "max_conn": 100,
            },
            "SESSIONS_SQL": sessions,
        }
    )
    payload = snapshot(await probes.ConnectionsProbe().collect(conn, ctx()), "sessions")
    assert limits == [20]
    assert payload["total"] == 37
    first, second = payload["sessions"]
    assert first == {
        "pid": 4242,
        "user": "orders_app",
        "application": "checkout",
        "state": "active",
        "wait_event_type": "Lock",
        "wait_event": "transactionid",
        "query_age_s": 12.346,
        "xact_age_s": 30.0,
        "query_id": "-8123",
    }
    assert second["application"] is None and second["query_id"] is None
    select_list = sql.SESSIONS_SQL.split("FROM pg_stat_activity")[0]
    assert re.search(r"\bquery\b", select_list) is None, "no query text"
    assert "client_addr" not in sql.SESSIONS_SQL
    empty = FakeConn(
        {
            "CONNECTIONS_SQL": {
                "active": 0,
                "idle": 0,
                "idle_in_txn": 0,
                "longest_txn_s": 0.0,
                "max_conn": 100,
            },
            "SESSIONS_SQL": [],
        }
    )
    assert snapshot(await probes.ConnectionsProbe().collect(empty, ctx()), "sessions") == {
        "total": 0,
        "sessions": [],
    }


@pytest.mark.fr("FR-COL-008")
async def test_fr_col_008_no_lock_waits_skips_blocking_pids() -> None:
    conn = FakeConn({"LOCKS_SQL": {"lock_waits": 0, "deadlocks": 7}})
    items = await probes.LocksProbe().collect(conn, ctx())
    assert samples(items) == {"lock_waits": 0.0, "deadlocks_total": 7.0, "blocked_sessions": 0.0}
    assert conn.ran == ["LOCKS_SQL"]
    assert not [i for i in items if isinstance(i, Snapshot)]


@pytest.mark.fr("FR-COL-008")
async def test_fr_col_008_blocking_chain_snapshot() -> None:
    def waiter(pid: int, blockers: list[int], wait_s: float) -> dict[str, Any]:
        return {
            "pid": pid,
            "blockers": blockers,
            "wait_event_type": "Lock",
            "wait_event": "relation",
            "query_id": 99,
            "wait_s": wait_s,
        }

    # 30 waits on 20, which waits on root 10; 40 waits on root 10 directly.
    blocked = [waiter(20, [10], 5.0), waiter(30, [20], 2.0), waiter(40, [10], 9.0)]
    root = {
        "pid": 10,
        "usename": "app",
        "application_name": "orders",
        "state": "idle in transaction",
        "query_id": 7,
        "xact_age_s": 61.0,
    }
    conn = FakeConn(
        {
            "LOCKS_SQL": {"lock_waits": 3, "deadlocks": 0},
            "BLOCKED_SQL": blocked,
            "BLOCKERS_SQL": lambda pids: [root] if pids == [10] else [],
        }
    )
    items = await probes.LocksProbe().collect(conn, ctx())
    assert samples(items)["blocked_sessions"] == 3.0
    chains = snapshot(items, "blocking_chain")["chains"]
    assert len(chains) == 1
    chain = chains[0]
    assert chain["root_pid"] == 10 and chain["root_state"] == "idle in transaction"
    assert [w["pid"] for w in chain["waiters"]] == [20, 30, 40]
    assert chain["max_wait_s"] == 9.0
    assert "query" not in str(chain).replace("query_id", ""), "no query text is captured"


@pytest.mark.fr("FR-COL-009")
async def test_fr_col_009_primary_reports_each_replica() -> None:
    conn = FakeConn(
        {
            "REPLICATION_ROLE_SQL": False,
            "PRIMARY_REPLICATION_SQL": [
                {"replica": "standby-a", "state": "streaming", "lag_bytes": 4096.0, "lag_s": 0.5},
                {"replica": "", "state": "catchup", "lag_bytes": 1e9, "lag_s": 120.0},
            ],
        }
    )
    items = await probes.ReplicationProbe().collect(conn, ctx())
    assert samples(items) == {"is_replica": 0.0, "replicas_connected": 2.0}
    assert labelled(items, "replica_lag_bytes") == {"standby-a": 4096.0, "unnamed": 1e9}
    assert labelled(items, "replica_lag_s") == {"standby-a": 0.5, "unnamed": 120.0}


@pytest.mark.fr("FR-COL-009")
@pytest.mark.parametrize(
    ("receiver", "state"), [("streaming", 0.0), ("starting", 1.0), (None, 2.0)]
)
async def test_fr_col_009_standby_lag_and_state(receiver: str | None, state: float) -> None:
    conn = FakeConn(
        {
            "REPLICATION_ROLE_SQL": True,
            "STANDBY_REPLICATION_SQL": {
                "receiver_status": receiver,
                "lag_bytes": 512.0,
                "lag_s": 3.0,
            },
        }
    )
    got = samples(await probes.ReplicationProbe().collect(conn, ctx()))
    assert got["is_replica"] == 1.0
    assert got["replica_lag_s"] == 3.0 and got["replica_lag_bytes"] == 512.0
    items = await probes.ReplicationProbe().collect(conn, ctx())
    state_sample = next(
        i for i in items if isinstance(i, Sample) and i.metric == "replication_state"
    )
    assert state_sample.value == state


def _statements(*rows: tuple[int, int, float, int]) -> list[dict[str, Any]]:
    return [
        {
            "userid": 10,
            "dbid": 5,
            "queryid": qid,
            "toplevel": True,
            "calls": calls,
            "total_exec_time": total,
            "rows": nrows,
        }
        for qid, calls, total, nrows in rows
    ]


TEXTS = {1: "SELECT * FROM orders WHERE id = $1", 2: "SELECT * FROM items WHERE sku = $1"}


@pytest.mark.fr("FR-COL-010")
async def test_fr_col_010_slow_queries_percentiles_and_top_queries() -> None:
    cycle: list[list[dict[str, Any]]] = [
        _statements((1, 100, 1000.0, 100), (2, 10, 10_000.0, 10), (3, 5, 50.0, 0)),
        # In this interval: q1 900 calls at 2 ms, q2 2 calls at 1500 ms, q3 reset (calls fell).
        _statements((1, 1000, 2800.0, 1000), (2, 12, 13_000.0, 12), (3, 1, 1.0, 0)),
    ]
    conn = FakeConn(
        {
            "STATEMENTS_EXTENSION_SQL": 1,
            "STATEMENTS_SQL": lambda: cycle.pop(0),
            "STATEMENT_TEXT_SQL": lambda ids: [{"queryid": i, "query": TEXTS[i]} for i in ids],
        }
    )
    probe = probes.QueriesProbe()
    assert await probe.collect(conn, ctx()) == [], "the first cycle only sets the baseline"
    items = await probe.collect(conn, ctx(slow_query_threshold_ms=1000))
    got = samples(items)
    assert got["slow_queries_count"] == 2.0
    assert got["query_latency_p50_ms"] == 2.0
    assert got["query_latency_p99_ms"] == 2.0
    assert got["query_latency_p95_ms"] == 2.0
    top = snapshot(items, "top_queries")["queries"]
    assert [q["query_id"] for q in top] == ["2", "1"], "largest total time first; reset skipped"
    assert top[0]["mean_ms"] == 1500.0 and top[0]["calls"] == 2
    assert top[0]["query"] == TEXTS[2]


@pytest.mark.fr("FR-COL-010")
async def test_fr_col_010_query_text_left_out_when_disabled() -> None:
    cycle = [_statements((1, 1, 1.0, 1)), _statements((1, 3, 5.0, 3))]
    conn = FakeConn({"STATEMENTS_EXTENSION_SQL": 1, "STATEMENTS_SQL": lambda: cycle.pop(0)})
    probe = probes.QueriesProbe()
    await probe.collect(conn, ctx())
    items = await probe.collect(conn, ctx(store_query_text=False))
    assert "query" not in snapshot(items, "top_queries")["queries"][0]
    assert "STATEMENT_TEXT_SQL" not in conn.ran


@pytest.mark.fr("FR-COL-010")
async def test_fr_col_010_missing_extension_is_a_capability_gap() -> None:
    with pytest.raises(CapabilityGap, match="not installed"):
        await probes.QueriesProbe().collect(FakeConn({"STATEMENTS_EXTENSION_SQL": 0}), ctx())

    def not_loaded() -> None:
        raise asyncpg.exceptions.ObjectNotInPrerequisiteStateError("must be loaded")

    conn = FakeConn({"STATEMENTS_EXTENSION_SQL": 1, "STATEMENTS_SQL": not_loaded})
    with pytest.raises(CapabilityGap, match="not usable"):
        await probes.QueriesProbe().collect(conn, ctx())


@pytest.mark.fr("FR-COL-010")
def test_fr_col_010_weighted_percentile() -> None:
    d = [
        probes.StatementDelta(1, 90, 90.0, 0),  # 1 ms
        probes.StatementDelta(2, 9, 90.0, 0),  # 10 ms
        probes.StatementDelta(3, 1, 1000.0, 0),  # 1000 ms
    ]
    assert probes.weighted_percentile(d, 0.5) == 1.0
    assert probes.weighted_percentile(d, 0.95) == 10.0
    assert probes.weighted_percentile(d, 0.995) == 1000.0
    assert probes.weighted_percentile([], 0.5) == 0.0


@pytest.mark.fr("FR-COL-011")
async def test_fr_col_011_bloat_dead_rows_vacuum_age_and_unused_indexes() -> None:
    conn = FakeConn(
        {
            "MAINTENANCE_SQL": [
                {"table_name": "public.orders", "live": 900.0, "dead": 100.0, "age_s": 3600.0},
                {"table_name": "public.items", "live": 50.0, "dead": 50.0, "age_s": None},
                {"table_name": "public.empty", "live": 0.0, "dead": 0.0, "age_s": 99999.0},
            ],
            "UNUSED_INDEXES_SQL": [
                {
                    "table_name": "public.orders",
                    "index_name": "orders_note_idx",
                    "size_bytes": 8192.0,
                }
            ],
        }
    )
    items = await probes.MaintenanceProbe().collect(conn, ctx())
    got = samples(items)
    assert got["dead_rows"] == 150.0
    assert got["bloat_ratio"] == pytest.approx(150 / 1100)
    assert got["last_vacuum_or_analyze_age_s"] == 3600.0, "tables with no rows are ignored"
    assert labelled(items, "bloat_ratio") == {"public.orders": 0.1, "public.items": 0.5}
    assert labelled(items, "dead_rows") == {"public.orders": 100.0, "public.items": 50.0}
    assert snapshot(items, "unused_indexes")["indexes"][0]["index"] == "orders_note_idx"


def _activity(**over: float) -> dict[str, float]:
    row = {
        "transactions": 1000.0,
        "rollbacks": 10.0,
        "rows_read": 5000.0,
        "rows_written": 300.0,
        "temp_bytes": 0.0,
        "blks_hit": 9000.0,
        "blks_read": 1000.0,
    }
    row.update(over)
    return row


@pytest.mark.fr("FR-COL-013")
async def test_fr_col_013_activity_counters_and_interval_ratios() -> None:
    rows = [
        _activity(),
        _activity(transactions=1100.0, rollbacks=15.0, blks_hit=9990.0, blks_read=1010.0),
        _activity(transactions=5.0),  # stats reset
    ]
    conn = FakeConn({"ACTIVITY_SQL": lambda: rows.pop(0)})
    probe = probes.ActivityProbe()
    first = samples(await probe.collect(conn, ctx()))
    assert first == {
        "transactions_total": 1000.0,
        "rows_read_total": 5000.0,
        "rows_written_total": 300.0,
        "temp_bytes_total": 0.0,
    }
    second = samples(await probe.collect(conn, ctx()))
    assert second["cache_hit_ratio"] == pytest.approx(99.0)
    assert second["rollback_ratio"] == pytest.approx(5.0)
    third = samples(await probe.collect(conn, ctx()))
    assert "cache_hit_ratio" not in third and "rollback_ratio" not in third


@pytest.mark.fr("FR-COL-014")
async def test_fr_col_014_capacity() -> None:
    conn = FakeConn(
        {
            "CAPACITY_SQL": {"db_size": 1e9, "uptime_s": 86400.0, "version_num": 180001},
            "TABLE_SIZES_SQL": [{"table_name": "public.orders", "size_bytes": 5e8}],
        }
    )
    items = await probes.CapacityProbe().collect(conn, ctx())
    assert samples(items) == {
        "db_size_bytes": 1e9,
        "uptime_s": 86400.0,
        "server_version_num": 180001.0,
    }
    assert labelled(items, "table_size_bytes") == {"public.orders": 5e8}
