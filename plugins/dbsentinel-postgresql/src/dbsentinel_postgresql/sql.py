"""Every query the PostgreSQL plugin runs. Read-only SELECTs on catalog and statistics views.

The contract suite (tests/contract) checks each entry in ALL_QUERIES. Needs pg_monitor.
"""

from __future__ import annotations

HEALTH_SQL = "SELECT 1"

CONNECTIONS_SQL = """
SELECT
  count(*) FILTER (WHERE state = 'active') AS active,
  count(*) FILTER (WHERE state = 'idle') AS idle,
  count(*) FILTER (WHERE state LIKE 'idle in transaction%') AS idle_in_txn,
  coalesce(extract(epoch FROM max(now() - xact_start)), 0)::float8 AS longest_txn_s,
  current_setting('max_connections')::int AS max_conn
FROM pg_stat_activity
WHERE backend_type = 'client backend'
"""

# FR-COL-015: the busiest client sessions, longest-running query first. No query text and no
# client address; total counts every non-idle session before the limit.
SESSIONS_SQL = """
SELECT pid, usename AS user_name, application_name, state, wait_event_type, wait_event,
       extract(epoch FROM now() - query_start)::float8 AS query_age_s,
       extract(epoch FROM now() - xact_start)::float8 AS xact_age_s,
       query_id, count(*) OVER () AS total
FROM pg_stat_activity
WHERE backend_type = 'client backend' AND state <> 'idle' AND pid <> pg_backend_pid()
ORDER BY query_start ASC NULLS LAST
LIMIT $1
"""

# Cheap first pass: pg_blocking_pids() is only called when this finds ungranted locks.
LOCKS_SQL = """
SELECT
  (SELECT count(*) FROM pg_locks WHERE NOT granted) AS lock_waits,
  (SELECT coalesce(sum(deadlocks), 0) FROM pg_stat_database) AS deadlocks
"""

BLOCKED_SQL = """
SELECT pid, pg_blocking_pids(pid) AS blockers,
       wait_event_type, wait_event, query_id,
       coalesce(extract(epoch FROM now() - query_start), 0)::float8 AS wait_s
FROM pg_stat_activity
WHERE cardinality(pg_blocking_pids(pid)) > 0
"""

BLOCKERS_SQL = """
SELECT pid, usename, application_name, state, query_id,
       coalesce(extract(epoch FROM now() - xact_start), 0)::float8 AS xact_age_s
FROM pg_stat_activity
WHERE pid = ANY($1::int[])
"""

REPLICATION_ROLE_SQL = "SELECT pg_is_in_recovery() AS in_recovery"

PRIMARY_REPLICATION_SQL = """
SELECT coalesce(application_name, '') AS replica, state,
       coalesce(pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn), 0)::float8 AS lag_bytes,
       coalesce(extract(epoch FROM replay_lag), 0)::float8 AS lag_s
FROM pg_stat_replication
"""

STANDBY_REPLICATION_SQL = """
SELECT
  (SELECT status FROM pg_stat_wal_receiver LIMIT 1) AS receiver_status,
  coalesce(pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn()), 0)::float8
    AS lag_bytes,
  CASE
    WHEN pg_last_wal_receive_lsn() = pg_last_wal_replay_lsn() THEN 0
    ELSE coalesce(extract(epoch FROM now() - pg_last_xact_replay_timestamp()), 0)
  END::float8 AS lag_s
"""

STATEMENTS_EXTENSION_SQL = """
SELECT count(*) AS installed FROM pg_extension WHERE extname = 'pg_stat_statements'
"""

# showtext => false keeps the per-minute read small; text is fetched for the top 20 only.
STATEMENTS_SQL = """
SELECT userid::bigint AS userid, dbid::bigint AS dbid, queryid, toplevel,
       calls, total_exec_time, rows
FROM pg_stat_statements(false)
WHERE queryid IS NOT NULL
"""

STATEMENT_TEXT_SQL = """
SELECT DISTINCT ON (queryid) queryid, query
FROM pg_stat_statements(true)
WHERE queryid = ANY($1::bigint[])
"""

ACTIVITY_SQL = """
SELECT
  coalesce(sum(xact_commit + xact_rollback), 0)::float8 AS transactions,
  coalesce(sum(xact_rollback), 0)::float8 AS rollbacks,
  coalesce(sum(tup_returned), 0)::float8 AS rows_read,
  coalesce(sum(tup_inserted + tup_updated + tup_deleted), 0)::float8 AS rows_written,
  coalesce(sum(temp_bytes), 0)::float8 AS temp_bytes,
  coalesce(sum(blks_hit), 0)::float8 AS blks_hit,
  coalesce(sum(blks_read), 0)::float8 AS blks_read
FROM pg_stat_database
WHERE datname IS NOT NULL
"""

CAPACITY_SQL = """
SELECT pg_database_size(current_database())::float8 AS db_size,
       extract(epoch FROM now() - pg_postmaster_start_time())::float8 AS uptime_s,
       current_setting('server_version_num')::int AS version_num
"""

TABLE_SIZES_SQL = """
SELECT n.nspname || '.' || c.relname AS table_name,
       pg_total_relation_size(c.oid)::float8 AS size_bytes
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'm', 'p')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname NOT LIKE 'pg_toast%'
ORDER BY 2 DESC
LIMIT 50
"""

MAINTENANCE_SQL = """
SELECT schemaname || '.' || relname AS table_name,
       n_live_tup::float8 AS live, n_dead_tup::float8 AS dead,
       extract(epoch FROM now() - greatest(last_vacuum, last_autovacuum,
                                           last_analyze, last_autoanalyze))::float8 AS age_s
FROM pg_stat_user_tables
"""

UNUSED_INDEXES_SQL = """
SELECT s.schemaname || '.' || s.relname AS table_name, s.indexrelname AS index_name,
       pg_relation_size(s.indexrelid)::float8 AS size_bytes
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE s.idx_scan = 0 AND NOT i.indisunique AND NOT i.indisprimary
ORDER BY 3 DESC
LIMIT 50
"""

# Roles that let a login change data or schema; FR-INV-002 flags any of them.
PRIVILEGES_SQL = """
SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls,
       pg_has_role(current_user, 'pg_write_all_data', 'MEMBER') AS write_all,
       pg_has_role(current_user, 'pg_monitor', 'MEMBER') AS monitor,
       current_setting('server_version_num')::int AS version_num,
       version() AS version
FROM pg_roles WHERE rolname = current_user
"""

ALL_QUERIES: dict[str, str] = {
    name: value
    for name, value in dict(globals()).items()
    if name.endswith("_SQL") and isinstance(value, str)
}
