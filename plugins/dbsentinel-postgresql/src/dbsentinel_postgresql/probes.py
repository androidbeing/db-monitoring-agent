"""PostgreSQL probes, one per metric group (specs/features/008-postgresql-collector.md).

Probes keep only the previous cumulative values they need for interval figures; the collector
creates one set of probes per instance. Counters are emitted raw; the collector writes rates.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import asyncpg

from dbsentinel.domain.models import MetricGroup, Sample, Snapshot
from dbsentinel.plugins.protocols import CapabilityGap, ProbeContext
from dbsentinel_postgresql import sql

DEFAULT_SLOW_QUERY_THRESHOLD_MS = 1000.0
TOP_QUERIES = 20
TOP_BLOAT_TABLES = 20
TOP_SESSIONS = 20

Items = list[Sample | Snapshot]


def _sample(ctx: ProbeContext, metric: str, value: float, **labels: str) -> Sample:
    return Sample(
        time=ctx.now, instance_id=ctx.instance_id, metric=metric, value=value, labels=labels
    )


def _snapshot(ctx: ProbeContext, kind: str, payload: dict[str, Any]) -> Snapshot:
    return Snapshot(time=ctx.now, instance_id=ctx.instance_id, kind=kind, payload=payload)


class HealthProbe:
    """FR-COL-007: up and round-trip latency."""

    group = MetricGroup.HEALTH
    default_interval_s = 30

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        started = time.perf_counter()
        await conn.fetchval(sql.HEALTH_SQL)
        latency_ms = (time.perf_counter() - started) * 1000
        return [_sample(ctx, "up", 1.0), _sample(ctx, "probe_latency_ms", latency_ms)]


class ConnectionsProbe:
    """FR-COL-007: client backend counts from pg_stat_activity. FR-COL-015: sessions snapshot."""

    group = MetricGroup.CONNECTIONS
    default_interval_s = 60

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        row = await conn.fetchrow(sql.CONNECTIONS_SQL)
        active, idle, max_conn = row["active"], row["idle"], row["max_conn"]
        values = {
            "connections_active": float(active),
            "connections_idle": float(idle),
            "connections_max": float(max_conn),
            "idle_in_txn_count": float(row["idle_in_txn"]),
            "longest_txn_s": float(row["longest_txn_s"]),
            "connections_used_pct": 100.0 * (active + idle) / max_conn if max_conn else 0.0,
        }
        items: Items = [_sample(ctx, k, v) for k, v in values.items()]
        items.append(
            _snapshot(
                ctx, "sessions", sessions_payload(await conn.fetch(sql.SESSIONS_SQL, TOP_SESSIONS))
            )
        )
        return items


def _age(value: Any) -> float | None:
    return None if value is None else round(float(value), 3)


def sessions_payload(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """FR-COL-015: busiest sessions without query text or client address."""
    return {
        "total": int(rows[0]["total"]) if rows else 0,
        "sessions": [
            {
                "pid": int(r["pid"]),
                "user": r["user_name"],
                "application": r["application_name"] or None,
                "state": r["state"],
                "wait_event_type": r["wait_event_type"],
                "wait_event": r["wait_event"],
                "query_age_s": _age(r["query_age_s"]),
                "xact_age_s": _age(r["xact_age_s"]),
                "query_id": None if r["query_id"] is None else str(r["query_id"]),
            }
            for r in rows
        ],
    }


def blocking_chains(
    blocked: Sequence[Mapping[str, Any]], blockers: Mapping[int, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Group blocked sessions under their root blockers (a blocker that is not itself blocked).

    No query text is kept, only query ids, so no literals leave the monitored database.
    """
    waits_on = {int(r["pid"]): [int(p) for p in r["blockers"]] for r in blocked}
    info = {int(r["pid"]): r for r in blocked}

    def roots(pid: int, seen: frozenset[int] = frozenset()) -> set[int]:
        parents = [p for p in waits_on.get(pid, []) if p not in seen]
        if not parents:
            return {pid}
        out: set[int] = set()
        for p in parents:
            out |= roots(p, seen | {pid})
        return out

    chains: dict[int, list[int]] = {}
    for pid in waits_on:
        for root in roots(pid):
            if root != pid:
                chains.setdefault(root, []).append(pid)
    result = []
    for root, waiters in sorted(chains.items()):
        b = blockers.get(root, {})
        result.append(
            {
                "root_pid": root,
                "root_user": b.get("usename"),
                "root_application": b.get("application_name"),
                "root_state": b.get("state"),
                "root_query_id": b.get("query_id"),
                "root_xact_age_s": b.get("xact_age_s"),
                "waiters": [
                    {
                        "pid": w,
                        "wait_s": info[w]["wait_s"],
                        "wait_event_type": info[w]["wait_event_type"],
                        "wait_event": info[w]["wait_event"],
                        "query_id": info[w]["query_id"],
                    }
                    for w in sorted(waiters)
                ],
                "max_wait_s": max(float(info[w]["wait_s"] or 0) for w in waiters),
            }
        )
    return result


class LocksProbe:
    """FR-COL-008: lock waits, blocked sessions, deadlocks and blocking chains."""

    group = MetricGroup.LOCKS
    default_interval_s = 60

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        row = await conn.fetchrow(sql.LOCKS_SQL)
        lock_waits = int(row["lock_waits"])
        items: Items = [
            _sample(ctx, "lock_waits", float(lock_waits)),
            _sample(ctx, "deadlocks_total", float(row["deadlocks"])),
        ]
        blocked: list[Mapping[str, Any]] = []
        if lock_waits:
            blocked = list(await conn.fetch(sql.BLOCKED_SQL))
        items.append(_sample(ctx, "blocked_sessions", float(len(blocked))))
        if blocked:
            waiting = {int(r["pid"]) for r in blocked}
            root_pids = sorted({int(p) for r in blocked for p in r["blockers"]} - waiting)
            blockers = {int(r["pid"]): r for r in await conn.fetch(sql.BLOCKERS_SQL, root_pids)}
            items.append(
                _snapshot(ctx, "blocking_chain", {"chains": blocking_chains(blocked, blockers)})
            )
        return items


REPLICATION_STATE = {"streaming": 0.0, "catchup": 1.0, "stopped": 2.0}


class ReplicationProbe:
    """FR-COL-009: role, lag and state, from the primary's or the standby's point of view."""

    group = MetricGroup.REPLICATION
    default_interval_s = 30

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        if await conn.fetchval(sql.REPLICATION_ROLE_SQL):
            row = await conn.fetchrow(sql.STANDBY_REPLICATION_SQL)
            status = row["receiver_status"]
            if status is None:
                state, state_value = "stopped", REPLICATION_STATE["stopped"]
            elif status == "streaming":
                state, state_value = "streaming", REPLICATION_STATE["streaming"]
            else:
                state, state_value = "catchup", REPLICATION_STATE["catchup"]
            return [
                _sample(ctx, "is_replica", 1.0),
                _sample(ctx, "replica_lag_s", float(row["lag_s"])),
                _sample(ctx, "replica_lag_bytes", float(row["lag_bytes"])),
                _sample(ctx, "replication_state", state_value, state=state),
            ]
        rows = await conn.fetch(sql.PRIMARY_REPLICATION_SQL)
        items: Items = [
            _sample(ctx, "is_replica", 0.0),
            _sample(ctx, "replicas_connected", float(len(rows))),
        ]
        for r in rows:
            name = r["replica"] or "unnamed"
            items.append(_sample(ctx, "replica_lag_bytes", float(r["lag_bytes"]), replica=name))
            items.append(_sample(ctx, "replica_lag_s", float(r["lag_s"]), replica=name))
        return items


@dataclass(frozen=True)
class StatementDelta:
    queryid: int
    calls: int
    total_ms: float
    rows: int

    @property
    def mean_ms(self) -> float:
        return self.total_ms / self.calls if self.calls else 0.0


StatementKey = tuple[int, int, int, bool]
StatementTotals = dict[StatementKey, tuple[int, float, int]]


def statement_deltas(previous: StatementTotals, current: StatementTotals) -> list[StatementDelta]:
    """Per-statement change since the previous cycle. A statement whose calls went down was
    reset; it is skipped, so a reset gives a gap and never a negative figure."""
    out = []
    for key, (calls, total, rows) in current.items():
        prev_calls, prev_total, prev_rows = previous.get(key, (0, 0.0, 0))
        if calls < prev_calls or total < prev_total:
            continue
        d_calls = calls - prev_calls
        if d_calls > 0:
            out.append(
                StatementDelta(key[2], d_calls, total - prev_total, max(rows - prev_rows, 0))
            )
    return out


def weighted_percentile(deltas: Iterable[StatementDelta], q: float) -> float:
    """Percentile of statement latency weighted by calls in the interval (Metrics catalog)."""
    items = sorted((d.mean_ms, d.calls) for d in deltas)
    total = sum(c for _, c in items)
    if not total:
        return 0.0
    threshold = q * total
    running = 0
    for mean, calls in items:
        running += calls
        if running >= threshold:
            return mean
    return items[-1][0]


class QueriesProbe:
    """FR-COL-010: slow queries, latency percentiles and top queries from pg_stat_statements."""

    group = MetricGroup.QUERIES
    default_interval_s = 60

    def __init__(self) -> None:
        self._previous: StatementTotals | None = None

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        if not await conn.fetchval(sql.STATEMENTS_EXTENSION_SQL):
            raise CapabilityGap("pg_stat_statements extension is not installed")
        try:
            rows = await conn.fetch(sql.STATEMENTS_SQL)
        except asyncpg.PostgresError as exc:  # installed but not in shared_preload_libraries
            raise CapabilityGap(f"pg_stat_statements is not usable: {exc.sqlstate}") from None
        current: StatementTotals = {
            (int(r["userid"]), int(r["dbid"]), int(r["queryid"]), bool(r["toplevel"])): (
                int(r["calls"]),
                float(r["total_exec_time"]),
                int(r["rows"]),
            )
            for r in rows
        }
        previous, self._previous = self._previous, current
        if previous is None:
            return []  # first cycle sets the baseline
        deltas = statement_deltas(previous, current)
        threshold = float(
            ctx.options.get("slow_query_threshold_ms", DEFAULT_SLOW_QUERY_THRESHOLD_MS)
        )
        items: Items = [
            _sample(
                ctx,
                "slow_queries_count",
                float(sum(d.calls for d in deltas if d.mean_ms > threshold)),
            ),
            _sample(ctx, "query_latency_p50_ms", weighted_percentile(deltas, 0.50)),
            _sample(ctx, "query_latency_p95_ms", weighted_percentile(deltas, 0.95)),
            _sample(ctx, "query_latency_p99_ms", weighted_percentile(deltas, 0.99)),
        ]
        top = _merge_by_queryid(deltas)[:TOP_QUERIES]
        if top:
            texts: dict[int, str] = {}
            if ctx.options.get("store_query_text", True):
                texts = {
                    int(r["queryid"]): str(r["query"])
                    for r in await conn.fetch(sql.STATEMENT_TEXT_SQL, [d.queryid for d in top])
                }
            payload = {
                "threshold_ms": threshold,
                "queries": [
                    {
                        "query_id": str(d.queryid),
                        "calls": d.calls,
                        "total_ms": round(d.total_ms, 3),
                        "mean_ms": round(d.mean_ms, 3),
                        "rows": d.rows,
                        **({"query": texts[d.queryid]} if d.queryid in texts else {}),
                    }
                    for d in top
                ],
            }
            items.append(_snapshot(ctx, "top_queries", payload))
        return items


def _merge_by_queryid(deltas: Iterable[StatementDelta]) -> list[StatementDelta]:
    """One entry per query id (users and databases summed), largest total time first."""
    merged: dict[int, StatementDelta] = {}
    for d in deltas:
        m = merged.get(d.queryid)
        merged[d.queryid] = (
            d
            if m is None
            else StatementDelta(
                d.queryid, m.calls + d.calls, m.total_ms + d.total_ms, m.rows + d.rows
            )
        )
    return sorted(merged.values(), key=lambda d: d.total_ms, reverse=True)


class MaintenanceProbe:
    """FR-COL-011: dead rows, bloat estimate (ADR 0012), vacuum age and unused indexes."""

    group = MetricGroup.MAINTENANCE
    default_interval_s = 21600

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        tables = list(await conn.fetch(sql.MAINTENANCE_SQL))
        live = sum(float(t["live"]) for t in tables)
        dead = sum(float(t["dead"]) for t in tables)
        items: Items = [
            _sample(ctx, "dead_rows", dead),
            _sample(ctx, "bloat_ratio", dead / (live + dead) if live + dead else 0.0),
        ]
        ages = [float(t["age_s"]) for t in tables if t["age_s"] is not None and t["live"] > 0]
        if ages:
            items.append(_sample(ctx, "last_vacuum_or_analyze_age_s", max(ages)))
        worst = sorted((t for t in tables if t["dead"] > 0), key=lambda t: t["dead"], reverse=True)
        for t in worst[:TOP_BLOAT_TABLES]:
            t_live, t_dead, name = float(t["live"]), float(t["dead"]), str(t["table_name"])
            items.append(_sample(ctx, "dead_rows", t_dead, table=name))
            items.append(_sample(ctx, "bloat_ratio", t_dead / (t_live + t_dead), table=name))
        unused = await conn.fetch(sql.UNUSED_INDEXES_SQL)
        items.append(
            _snapshot(
                ctx,
                "unused_indexes",
                {
                    "indexes": [
                        {
                            "table": r["table_name"],
                            "index": r["index_name"],
                            "size_bytes": r["size_bytes"],
                        }
                        for r in unused
                    ]
                },
            )
        )
        return items


class ActivityProbe:
    """FR-COL-013: throughput counters and interval cache hit and rollback ratios."""

    group = MetricGroup.THROUGHPUT
    default_interval_s = 60

    def __init__(self) -> None:
        self._previous: Mapping[str, float] | None = None

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        row = dict(await conn.fetchrow(sql.ACTIVITY_SQL))
        items: Items = [
            _sample(ctx, "transactions_total", row["transactions"]),
            _sample(ctx, "rows_read_total", row["rows_read"]),
            _sample(ctx, "rows_written_total", row["rows_written"]),
            _sample(ctx, "temp_bytes_total", row["temp_bytes"]),
        ]
        previous, self._previous = self._previous, row
        if previous is not None:
            d = {k: row[k] - previous[k] for k in row}
            if all(v >= 0 for v in d.values()):  # a stats reset gives a gap
                blocks = d["blks_hit"] + d["blks_read"]
                if blocks:
                    items.append(_sample(ctx, "cache_hit_ratio", 100.0 * d["blks_hit"] / blocks))
                if d["transactions"]:
                    items.append(
                        _sample(ctx, "rollback_ratio", 100.0 * d["rollbacks"] / d["transactions"])
                    )
        return items


class CapacityProbe:
    """FR-COL-014: database and table sizes, uptime and version."""

    group = MetricGroup.CAPACITY
    default_interval_s = 900

    async def collect(self, conn: Any, ctx: ProbeContext) -> Items:
        row = await conn.fetchrow(sql.CAPACITY_SQL)
        items: Items = [
            _sample(ctx, "db_size_bytes", float(row["db_size"])),
            _sample(ctx, "uptime_s", float(row["uptime_s"])),
            _sample(ctx, "server_version_num", float(row["version_num"])),
        ]
        for t in await conn.fetch(sql.TABLE_SIZES_SQL):
            items.append(
                _sample(ctx, "table_size_bytes", float(t["size_bytes"]), table=str(t["table_name"]))
            )
        return items
