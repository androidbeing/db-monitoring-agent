-- Agent store schema, first cut (ADR 0002). PostgreSQL 18 + TimescaleDB.
-- Applied by Alembic once the SQLAlchemy store lands; kept as plain SQL for review.

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS team (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    channel_routes jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS instance (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    engine text NOT NULL,
    host text NOT NULL,
    port integer NOT NULL,
    database text NOT NULL,
    environment text NOT NULL,
    team_id uuid REFERENCES team (id),
    tags jsonb NOT NULL DEFAULT '{}',
    credential_ref text NOT NULL,          -- a reference such as env:NAME, never a secret
    collection_config jsonb NOT NULL DEFAULT '{}',
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- One narrow table for every metric, so new metrics need no schema change.
CREATE TABLE IF NOT EXISTS sample (
    time timestamptz NOT NULL,
    instance_id uuid NOT NULL,
    metric text NOT NULL,
    value double precision NOT NULL,
    labels jsonb NOT NULL DEFAULT '{}'
);
SELECT create_hypertable('sample', by_range('time'), if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS sample_instance_metric_time
    ON sample (instance_id, metric, time DESC);

ALTER TABLE sample SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'instance_id, metric'
);
SELECT add_compression_policy('sample', INTERVAL '7 days', if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS snapshot (
    time timestamptz NOT NULL,
    instance_id uuid NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL
);
SELECT create_hypertable('snapshot', by_range('time'), if_not_exists => TRUE);

-- Retention defaults; the app re-applies these from config (retention.* settings).
SELECT add_retention_policy('sample', INTERVAL '14 days', if_not_exists => TRUE);
SELECT add_retention_policy('snapshot', INTERVAL '30 days', if_not_exists => TRUE);

-- TODO(FR-UI-002): continuous aggregates sample_rollup_5m (90 days) and sample_rollup_1h (2 years).
