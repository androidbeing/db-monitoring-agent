# 0014. Metric series: fixed steps, UTC buckets and two rollups

Status: proposed

## Context

The instance page (FR-UI-002) charts any range from 1 hour to 90 days. Raw samples are kept for
14 days (ADR 0009) and a health metric arrives every 30 seconds, so a 90 day chart cannot read raw
samples, and even a 7 day chart would send far more points than a browser can draw. The product
spec already names `sample_rollup_5m` and `sample_rollup_1h` and says the server picks raw data
or a rollup by range length.

## Decision

- Steps come from a fixed ladder: 60, 300, 900, 3600, 21600 and 86400 seconds. The default is the
  smallest step that gives at most 720 buckets; an explicit step may give up to 2000.
- Buckets are aligned to UTC with `date_bin` from 2000-01-01 00:00 UTC, so the same range always
  gives the same buckets and a daily step starts at midnight UTC.
- Each bucket returns `avg`, `min`, `max` and `count`. Empty buckets are left out.
- The step decides the source: 60 s reads raw samples, 300 and 900 s read `sample_rollup_5m`,
  3600 s and up read `sample_rollup_1h`. A coarser step is built from a rollup by combining min,
  max, sum and count, so the average is exact.
- The rollups are TimescaleDB continuous aggregates over `sample`, real-time (not materialised
  only), with refresh windows of 2 and 3 days and retention of 90 days and 2 years. They are
  created `WITH NO DATA` so the migration can run inside its transaction.
- Where the store has no rollups (plain PostgreSQL, the in-memory store), every step reads raw
  samples, and the response says `raw`.

## Consequences

- A chart beyond 14 days needs TimescaleDB, which the agent store image ships.
- The rollups keep no percentiles; p95 per bucket needs another column or a later ADR.
- Retention for the rollups is set by the migration; re-applying it from settings is still open,
  as it is for raw samples and snapshots.
