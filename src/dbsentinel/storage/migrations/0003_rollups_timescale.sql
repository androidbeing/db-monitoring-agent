-- Rollups of sample for long chart ranges (FR-API-003, ADR 0014). TimescaleDB only; on plain
-- PostgreSQL this file is skipped and every step reads raw samples.
-- Created WITH NO DATA so they can be created inside the migration's transaction; the refresh
-- policies fill them, and real-time aggregation covers what is not materialised yet.

CREATE MATERIALIZED VIEW IF NOT EXISTS sample_rollup_5m
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '5 minutes', time) AS bucket,
       instance_id, metric, labels,
       min(value) AS min, max(value) AS max, sum(value) AS sum, count(*) AS count
FROM sample
GROUP BY bucket, instance_id, metric, labels
WITH NO DATA;

CREATE MATERIALIZED VIEW IF NOT EXISTS sample_rollup_1h
WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
SELECT time_bucket(INTERVAL '1 hour', time) AS bucket,
       instance_id, metric, labels,
       min(value) AS min, max(value) AS max, sum(value) AS sum, count(*) AS count
FROM sample
GROUP BY bucket, instance_id, metric, labels
WITH NO DATA;

SELECT add_continuous_aggregate_policy('sample_rollup_5m',
    start_offset => INTERVAL '2 days', end_offset => INTERVAL '5 minutes',
    schedule_interval => INTERVAL '5 minutes', if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('sample_rollup_1h',
    start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour',
    schedule_interval => INTERVAL '1 hour', if_not_exists => TRUE);

-- Retention defaults from the product spec (5 minute rollups 90 days, 1 hour rollups 2 years).
SELECT add_retention_policy('sample_rollup_5m', INTERVAL '90 days', if_not_exists => TRUE);
SELECT add_retention_policy('sample_rollup_1h', INTERVAL '730 days', if_not_exists => TRUE);
