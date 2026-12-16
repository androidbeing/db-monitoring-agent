# 0002. Metric storage on PostgreSQL with TimescaleDB

Date: 2026-12-16 · Status: accepted

## Context
The agent stores configuration and state (instances, rules, alerts, audit) and a large volume of
time-series samples. Retention, rollups and compression are needed (spec: Data model).

## Decision
One PostgreSQL 18 database with the TimescaleDB extension holds both the metadata tables and a
narrow `sample` hypertable (`time, instance_id, metric, value, labels`), so new metrics need no
schema change. Continuous aggregates provide 5 minute and 1 hour rollups. All access goes through
a `MetricStore` interface so another backend can be added.

Amazon RDS does not offer the TimescaleDB extension, so the store runs self-managed (container,
VM or on-premises) or on Timescale's own cloud.

## Alternatives considered
- Prometheus or VictoriaMetrics for samples plus PostgreSQL for metadata: two systems to run.
- Plain PostgreSQL with partitioning: retention and rollups would be hand-built.

## Consequences
One store to back up and secure. Retention periods come from config (ADR 0009).
