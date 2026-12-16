# Engine: PostgreSQL 18

Phase 1 pilot · Plugin: `plugins/dbsentinel-postgresql` (asyncpg) · Supported major versions: 18

Runs against self-hosted PostgreSQL, Amazon RDS for PostgreSQL and RDS on Outposts.

## Least-privilege login

```sql
CREATE ROLE dbsentinel_monitor LOGIN PASSWORD '<from your secret store>';
GRANT pg_monitor TO dbsentinel_monitor;
-- Optional, for query metrics: CREATE EXTENSION pg_stat_statements; (needs
-- shared_preload_libraries; on RDS set it in the parameter group)
```

The plugin connects with `default_transaction_read_only=on` and `statement_timeout=5000`.
`check_privileges` (FR-INV-002) flags superuser, CREATEROLE, CREATEDB, BYPASSRLS and membership
of `pg_write_all_data`, and reports a missing `pg_monitor`.

## Metric map

| Neutral metric | Source | Status |
|---|---|---|
| up, probe_latency_ms | `SELECT 1`, timed by the collector | built |
| connections_active, connections_idle, idle_in_txn_count | `pg_stat_activity` (client backends) | built |
| connections_max | `current_setting('max_connections')` | built |
| connections_used_pct | derived: (active + idle) / max | built |
| uptime_s, version | `pg_postmaster_start_time()`, `version()` | planned |
| longest_txn_s | `pg_stat_activity.xact_start` | planned |
| transactions_per_s | `pg_stat_database` xact_commit + xact_rollback (rate) | planned |
| rows_read_per_s, rows_written_per_s | `pg_stat_database` tup_* (rate) | planned |
| query_latency_p50/p95/p99_ms, top_queries, slow_queries_count | `pg_stat_statements` | planned, needs extension |
| lock_waits, blocked_sessions, deadlocks_total, blocking_chains | `pg_locks`, `pg_blocking_pids()`, `pg_stat_database.deadlocks` | planned |
| cache_hit_ratio | `pg_stat_database` blks_hit / (blks_hit + blks_read) | planned |
| temp_bytes_per_s | `pg_stat_database.temp_bytes` (rate) | planned |
| replica_lag_s, replica_lag_bytes, replication_state | `pg_stat_replication`, `pg_last_xact_replay_timestamp()` | planned |
| db_size_bytes, table_size_bytes | `pg_database_size()`, `pg_total_relation_size()` | planned |
| bloat_ratio, dead_rows, last_vacuum_or_analyze_age_s | `pg_stat_user_tables` | planned |
| unused_indexes | `pg_stat_user_indexes` (idx_scan = 0) | planned |
| errors_per_s, rollback_ratio | `pg_stat_database` | planned |
| cpu_pct, memory_pct, disk_iops, storage_used_pct | CloudWatch and RDS API (not the DB connection) | planned |

## Gaps
- `missing_index_hints`: PostgreSQL has no built-in equivalent; left empty.
- `last_backup_age_s`: comes from the RDS API or the backup tool, not the database.

## Rule pack (FR-AGT-002, planned)
Unused indexes, table bloat, idle-in-transaction sessions.
