# Engine: SQL Server 2025

Phase 2 · Plugin: `plugins/dbsentinel-sqlserver` (not started; aioodbc over the Microsoft ODBC
driver) · Supported major versions: 17 (SQL Server 2025) only

Runs against self-hosted SQL Server, Amazon RDS for SQL Server and RDS on Outposts.

## Least-privilege login

```sql
CREATE LOGIN dbsentinel_monitor WITH PASSWORD = '<from your secret store>';
GRANT VIEW SERVER STATE TO dbsentinel_monitor;
GRANT VIEW ANY DEFINITION TO dbsentinel_monitor;
```

## Metric map (planned)

| Neutral metric | Source |
|---|---|
| up, probe_latency_ms | `SELECT 1` |
| version, uptime_s | `SERVERPROPERTY('ProductVersion')`, `sys.dm_os_sys_info.sqlserver_start_time` |
| connections_* | `sys.dm_exec_sessions`, `@@MAX_CONNECTIONS` |
| transactions_per_s, queries_per_s | `sys.dm_os_performance_counters` (Batch Requests/sec, rate) |
| query latency, top_queries | Query Store (`sys.query_store_runtime_stats`) |
| locks, blocking_chains | `sys.dm_tran_locks`, `sys.dm_exec_requests.blocking_session_id` |
| cache_hit_ratio | Page life expectancy and buffer cache hit ratio counters |
| replica_lag_s, replication_state | Availability group DMVs |
| missing_index_hints | `sys.dm_db_missing_index_details` |
| unused_indexes | `sys.dm_db_index_usage_stats` |

## Open
- Confirm Query Store is enabled on the pilot instances.
