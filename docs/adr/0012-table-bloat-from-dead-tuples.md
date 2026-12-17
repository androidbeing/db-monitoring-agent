# 0012. Estimate table bloat from dead tuple counts

Date: 2026-12-16 · Status: accepted

## Context
FR-COL-011 needs a `bloat_ratio` per table for the PostgreSQL pilot. Exact bloat needs the
`pgstattuple` extension, which reads every page of a table, or a statistics-based estimate query
that is long, version-sensitive and still approximate. Probes must stay cheap and read only
catalog and statistics views (FR-COL-004).

## Decision
`bloat_ratio` is `n_dead_tup / (n_live_tup + n_dead_tup)` from `pg_stat_user_tables`, per table and
summed over the connected database. It measures dead rows that vacuum has not yet reclaimed, which
is the bloat signal operators act on (vacuum lagging, long transactions holding back cleanup). It
runs every 6 hours with the maintenance group.

## Alternatives considered
- `pgstattuple`: exact, but a full scan of each table and an extension to install.
- The page-count estimate from `pg_class` and `pg_stats`: closer to on-disk bloat after vacuum,
  but slow on large catalogs and hard to keep correct across versions.

## Consequences
Free space left after vacuum (space not yet returned to the OS) is not counted, so a table can
show a low ratio and still be larger than needed; `table_size_bytes` (FR-COL-014) shows growth.
Counts are estimates kept by the statistics system and reset with `pg_stat_reset()`.
