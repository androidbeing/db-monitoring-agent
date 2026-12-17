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

Spec: [PostgreSQL collector](../features/008-postgresql-collector.md). Counters (`*_total`) are
stored raw and their per-second rate is written beside them (`*_per_s`).

| Neutral metric | Source | Status |
|---|---|---|
| up, probe_latency_ms | `SELECT 1`, timed by the collector | built |
| connections_active, connections_idle, idle_in_txn_count, longest_txn_s | `pg_stat_activity` (client backends) | built |
| connections_max | `current_setting('max_connections')` | built |
| sessions (snapshot, FR-COL-015) | `pg_stat_activity` client backends that are not idle, top 20, no query text or client address | built |
| connections_used_pct | derived: (active + idle) / max | built |
| uptime_s, server_version_num | `pg_postmaster_start_time()`, `server_version_num` | built |
| transactions_total → transactions_per_s | `pg_stat_database` xact_commit + xact_rollback | built |
| rows_read_total, rows_written_total → *_per_s | `pg_stat_database` tup_returned; tup_inserted + tup_updated + tup_deleted | built |
| query_latency_p50/p95/p99_ms, top_queries, slow_queries_count | `pg_stat_statements`, interval deltas weighted by calls | built, needs extension |
| lock_waits, blocked_sessions, deadlocks_total, blocking_chain | `pg_locks`, `pg_blocking_pids()`, `pg_stat_database.deadlocks` | built |
| cache_hit_ratio | `pg_stat_database` blks_hit / (blks_hit + blks_read), per interval | built |
| temp_bytes_total → temp_bytes_per_s | `pg_stat_database.temp_bytes` | built |
| is_replica, replicas_connected, replica_lag_s, replica_lag_bytes, replication_state | `pg_stat_replication`, `pg_stat_wal_receiver`, `pg_last_xact_replay_timestamp()` | built |
| db_size_bytes, table_size_bytes (top 50) | `pg_database_size()`, `pg_total_relation_size()` | built |
| bloat_ratio, dead_rows, last_vacuum_or_analyze_age_s | `pg_stat_user_tables` (estimate, ADR 0012) | built |
| unused_indexes | `pg_stat_user_indexes` (idx_scan = 0, not unique) | built |
| rollback_ratio | `pg_stat_database`, per interval | built |
| errors_per_s | no counter in the database; needs logs | gap |
| cpu_pct, memory_pct, disk_iops, storage_used_pct | CloudWatch and RDS API (not the DB connection) | planned |

Per-database views (`pg_stat_user_tables`, `pg_stat_user_indexes`, table sizes) cover the database
named in the instance; register one instance per database to cover others.

## Gaps
- `errors_per_s`: PostgreSQL keeps no error counter; it needs log parsing (out of scope).
- `missing_index_hints`: PostgreSQL has no built-in equivalent; left empty.
- `last_backup_age_s`: comes from the RDS API or the backup tool, not the database.

## Rule pack (FR-AGT-002, planned)
Unused indexes, table bloat, idle-in-transaction sessions.
