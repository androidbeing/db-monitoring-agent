-- TimescaleDB features for the agent store (ADR 0002). Needs the timescaledb extension, which
-- the store image ships; skipped with a warning on plain PostgreSQL (tests and dev only).

CREATE EXTENSION IF NOT EXISTS timescaledb;

SELECT create_hypertable('sample', by_range('time'), if_not_exists => TRUE, migrate_data => TRUE);
ALTER TABLE sample SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'instance_id, metric'
);
SELECT add_compression_policy('sample', INTERVAL '7 days', if_not_exists => TRUE);

SELECT create_hypertable('snapshot', by_range('time'), if_not_exists => TRUE, migrate_data => TRUE);

-- Retention defaults; the app re-applies these from config (retention.* settings, ADR 0009).
SELECT add_retention_policy('sample', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('snapshot', INTERVAL '30 days', if_not_exists => TRUE);

-- TODO(FR-UI-002): continuous aggregates sample_rollup_5m (90 days) and sample_rollup_1h (2 years).
