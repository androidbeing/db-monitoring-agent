-- Agent store schema, first cut (ADR 0002). Plain PostgreSQL 18 tables; TimescaleDB features
-- (hypertables, compression, retention) are in 0002_timescale.sql.
-- Applied in order by dbsentinel.storage.pg_store.apply_migrations, which records each file in
-- schema_migration. Alembic takes over once the SQLAlchemy metadata store lands.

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
CREATE INDEX IF NOT EXISTS sample_instance_metric_time
    ON sample (instance_id, metric, time DESC);

CREATE TABLE IF NOT EXISTS snapshot (
    time timestamptz NOT NULL,
    instance_id uuid NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshot_instance_kind_time
    ON snapshot (instance_id, kind, time DESC);
