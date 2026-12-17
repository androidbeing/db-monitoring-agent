# PostgreSQL 18 collector

Status: draft · Phase: Phase 1 (pilot) · Source: [product spec](../000-product-spec.md#metrics-catalog),
[collection](002-collection.md), [engine map](../engines/postgresql.md)

## User story

As the Monitoring team, which owns the PostgreSQL 18 pilot databases, I get connections, locks,
replication lag, slow queries, table bloat and the other catalog metrics for each pilot database
stored in the agent store on schedule, so status, alerts and the dashboard have data to work from,
without the agent ever writing to a monitored database.

## Scope

This spec refines FR-COL-001 to FR-COL-005 for the PostgreSQL plugin and adds the requirements
below. Every probe follows the plugin rules: read-only queries on catalog and statistics views,
session `default_transaction_read_only=on` and `statement_timeout=5000`, login with `pg_monitor`.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-COL-006 | Store samples and snapshots in the agent store | Samples go to the `sample` table and snapshots to `snapshot` in the agent store (PostgreSQL 18 + TimescaleDB, ADR 0002); the store applies its own migrations at startup and records them; `latest()` returns the newest instance-level (unlabelled) value per metric; a counter marked `counter` is stored raw and its per-second rate is written beside it, and a counter reset writes no rate (gap, not a negative value) | M |
| FR-COL-007 | Connections and sessions | Health probe emits `up` and `probe_latency_ms`; connections probe emits `connections_active`, `connections_idle`, `connections_max`, `connections_used_pct`, `idle_in_txn_count` and `longest_txn_s` from `pg_stat_activity` client backends | M |
| FR-COL-008 | Locks | Locks probe emits `lock_waits` (ungranted locks), `blocked_sessions` and `deadlocks_total` (counter); a `blocking_chain` snapshot with root blocker, waiters and wait time is written only when sessions are blocked; `pg_blocking_pids()` runs only when ungranted locks exist; no query text is captured | M |
| FR-COL-009 | Replication | On a primary: `is_replica` = 0, `replicas_connected`, and per replica (label `replica`) `replica_lag_bytes` and `replica_lag_s` from `pg_stat_replication`; on a standby: `is_replica` = 1, `replica_lag_s` (0 when all received WAL is replayed), `replica_lag_bytes` (received minus replayed) and `replication_state` (0 streaming, 1 catching up, 2 stopped) | M |
| FR-COL-010 | Slow queries | From `pg_stat_statements`, per interval: `slow_queries_count` (calls of statements whose mean time in the interval is over the threshold, default 1000 ms, configurable per instance), `query_latency_p50_ms`, `query_latency_p95_ms`, `query_latency_p99_ms` weighted by calls, and a `top_queries` snapshot of the top 20 statements by time with query id, calls, mean and total time and rows; text is the normalised statement (literals already replaced by `pg_stat_statements`) and is left out when `retention.store_query_text` is false; the first cycle and a stats reset write no interval values; a missing or unloaded extension is reported as a capability gap, not an error | M |
| FR-COL-011 | Table bloat and maintenance | Maintenance probe (6 h) emits instance-level `dead_rows` and `bloat_ratio` (dead over live plus dead tuples), per-table values (label `table`) for the 20 tables with most dead rows, `last_vacuum_or_analyze_age_s` (oldest among tables with rows), and an `unused_indexes` snapshot of non-unique indexes with `idx_scan` = 0, largest first (top 50); the bloat estimate method is in ADR 0012 | M |
| FR-COL-012 | Run collection for registered instances | A collection service schedules every enabled PostgreSQL instance per metric group, resolves its credential at connect time (env or AWS Secrets Manager), keeps one connection per instance and runs that instance's probes one at a time on it, reconnects after a failure, records the time of the last cycle per instance for `GET /health/collector`, counts each failed health probe toward FR-COL-003 (`health_probe_failures`), writes `up` = 0 once the instance is down (3 in a row by default) and reports it once, records a capability gap per metric group, and stops collecting a disabled instance within one sync (30 s) | M |
| FR-COL-013 | Database activity | Activity probe emits counters `transactions_total`, `rows_read_total`, `rows_written_total`, `temp_bytes_total` (rates `transactions_per_s`, `rows_read_per_s`, `rows_written_per_s`, `temp_bytes_per_s` come from FR-COL-006) and, per interval, `cache_hit_ratio` and `rollback_ratio` in %, from `pg_stat_database` summed over databases | S |
| FR-COL-014 | Capacity | Capacity probe (15 min) emits `db_size_bytes` for the connected database, `table_size_bytes` for the 50 largest tables (label `table`), `uptime_s` and `server_version_num` | S |

Priority: M = must for MVP, S = should, C = could.

## Credentials

`credential_ref` is resolved when the collector connects. `env:NAME` reads an environment variable
(dev). `aws:<secret id>` reads AWS Secrets Manager (ADR 0008): the secret is either a full DSN
string or the JSON that RDS writes (`username`, `password`, `host`, `port`, `dbname`); values are
cached for 5 minutes and never logged.

## Tasks

- [x] Spec and ADR 0012 for the bloat estimate
- [x] Split SQL, probes and plugin; contract test checks every query is a read-only SELECT
- [x] Connections, locks, replication, queries, maintenance, activity and capacity probes
- [x] Agent store on asyncpg with migrations; plain PostgreSQL fallback when TimescaleDB is absent (tests only)
- [x] Counter rates at write time with labels; reset makes a gap
- [x] Collection service, wired into the API lifespan; AWS Secrets Manager provider
- [x] Integration tests against PostgreSQL 18 in CI, store tests against TimescaleDB on PostgreSQL 18
- [x] Availability alert on FR-COL-003 ([alert engine](009-alert-engine.md), FR-ALR-006)
- [ ] Metrics and snapshot read endpoints for the dashboard (FR-UI-002)
- [ ] Leases for several workers (Phase 3)

## Out of scope

- Writing to, or tuning, a monitored database; suggestions come from the rule pack (FR-AGT-002)
- Host metrics (CloudWatch), log parsing, `missing_index_hints` (PostgreSQL has no equivalent)
- Exact bloat with `pgstattuple` (it reads whole tables; see ADR 0012)

## Tests

Tests name the requirement they cover, for example `test_fr_col_008_blocking_chain_snapshot`, and
carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them. Integration tests need
`DBSENTINEL_TEST_PG_DSN` (a PostgreSQL 18 with `pg_stat_statements` preloaded) and store tests
need `DBSENTINEL_TEST_STORE_DSN`; CI starts both.
