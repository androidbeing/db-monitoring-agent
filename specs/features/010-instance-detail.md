# Instance detail page

Status: draft · Phase: Phase 1 (pilot) · Source: [product spec](../000-product-spec.md#rest-api),
[dashboard](006-dashboard.md), [API and reporting](007-api-and-reporting.md),
[ADR 0002](../../docs/adr/0002-metric-storage-on-timescaledb.md),
[ADR 0014](../../docs/adr/0014-metric-series-buckets-and-rollups.md)

## User story

As an on-call operator who gets an alert for a pilot database (UC2), I open that instance's page,
pick a time range from the last hour to the last 90 days, and see its status, open alerts, charts
for each metric group, the top queries, the busiest sessions and any blocking chains for that
window. The page reads everything through the REST API, so an integrator can get the same data.

## Scope

This spec refines FR-UI-002 and adds FR-API-003 to FR-API-005 (the endpoints the page uses) and
FR-COL-015 (the sessions snapshot the page's sessions table needs). The fleet overview (FR-UI-001)
and the alerts pages (FR-UI-003) come next and reuse the client and endpoints here.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-API-003 | Metric time series | `GET /instances/{id}/metrics?names=&from=&to=&step=&labelled=` (viewer). `names` is a comma-separated list of 1 to 50 metric names, each in the instance engine's metric map with kind `gauge` or `counter`, or 422 naming the first unknown one. `from` and `to` are ISO 8601 with an offset; they default to the last hour; `from` must be before `to` and the range at most 90 days, or 422. `step` is one of 60, 300, 900, 3600, 21600 or 86400 seconds; by default the smallest step that gives at most 720 buckets, and an explicit step that gives more than 2000 buckets is refused with 422. Each bucket is aligned to UTC and holds `avg`, `min`, `max` and `count`; empty buckets are left out, so gaps stay gaps. Every requested metric is returned as a series, with its unit and group, even with no points. Labelled series (per table, per replica) are included only with `labelled=true`. The response names its source: `raw` for 60 s steps, `rollup_5m` for 300 and 900 s, `rollup_1h` for 3600 s and up, or `raw` when the store has no rollups. Unknown instance is 404 | M |
| FR-API-004 | Snapshots | `GET /instances/{id}/snapshots/{kind}?at=` (viewer) returns the newest snapshot of that kind written at or before `at` (default now), with its time. `kind` is `top_queries`, `sessions`, `blocking_chain` or `unused_indexes`, or 422. No snapshot is 404 | M |
| FR-API-005 | Metric catalog | `GET /metrics/catalog` (viewer) lists every metric of the installed engine plugins with its group, unit, kind, the source view it comes from and the engines that support it, sorted by group and name | S |
| FR-COL-015 | Sessions snapshot | The PostgreSQL connections probe writes a `sessions` snapshot each run with up to 20 client backends that are not idle, longest-running query first: pid, user, application name, state, wait event type and name, query age, transaction age and query id. The agent's own session is left out. No query text and no client address are kept | M |
| FR-UI-002 | Instance detail page | The Instance page picks an instance from the list or from the `instance` query parameter. A range picker offers 1 h, 6 h, 24 h, 7 d, 30 d and 90 d, plus a custom range of whole days up to 90 days. The header shows the instance's engine, environment and team, its status, score and reasons, and the number of open alerts by severity. One tab per metric group the engine has gauges for, in a fixed order, holds Plotly charts: one chart per unit in the group, one line per metric (the bucket average), with a min to max band when the chart has one metric. Per table and per replica series are shown when the viewer asks for them. The Queries tab has the top queries table, the Connections tab the sessions table, the Locks tab the blocking chains when a snapshot is less than 2 minutes older than the end of the range, and the Maintenance tab the unused indexes. Each table says when its snapshot was taken. A metric group with no data says so instead of showing an empty chart. The page uses only the REST API | M |

Priority: M = must for MVP, S = should, C = could.

## Charts

Metric groups appear in this order: health, connections, throughput, queries, locks, cache and
I/O, replication, capacity, maintenance, errors. Only metrics of kind `gauge` are charted, which
includes the per-second rates written beside each counter; the raw cumulative counters and
`server_version_num` are left out. `up` is charted as a step line.

## Rollups

The agent store keeps raw samples for 14 days, so a 30 or 90 day chart needs rollups.
`0003_rollups_timescale.sql` adds two TimescaleDB continuous aggregates over `sample`:

| View | Bucket | Columns | Refresh | Kept for |
|---|---|---|---|---|
| `sample_rollup_5m` | 5 minutes | instance_id, metric, labels, min, max, sum, count | every 5 minutes, last 2 days | 90 days |
| `sample_rollup_1h` | 1 hour | the same | every hour, last 3 days | 2 years |

Both are real-time aggregates, so the newest bucket includes samples not yet materialised. A
coarser step is built from them with `date_bin`, taking the min of the mins, the max of the maxes,
and the sum of the sums over the sum of the counts for the average. On plain PostgreSQL (tests
and dev) the migration is skipped and every step reads raw samples. See ADR 0014.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `DBSENTINEL_API_URL` (dashboard) | `http://localhost:8000` | Where the dashboard reaches the API |

## Tasks

- [x] `MetricStore.series` with bucketed min, max, avg and count, in memory and on the agent store (FR-API-003)
- [x] Rollup continuous aggregates and the source choice by step (FR-API-003, ADR 0014)
- [x] `GET /instances/{id}/metrics` with validation and defaults (FR-API-003)
- [x] `GET /instances/{id}/snapshots/{kind}?at=` (FR-API-004)
- [x] `GET /metrics/catalog` (FR-API-005)
- [x] Sessions snapshot in the PostgreSQL connections probe (FR-COL-015)
- [x] API client methods and the Instance page with charts and tables (FR-UI-002)
- [ ] Benchmark of a 24 h metric query on a seeded store (NFR-005), with the API performance work

## Out of scope

- p95 per bucket (the rollups keep min, max, sum and count)
- Re-applying rollup retention from `retention.*` settings at startup (the migration sets the defaults)
- Cursor pagination on series (a series is bounded by the 2000 bucket limit)
- Links from the fleet page and alert emails to this page (FR-UI-001 and FR-UI-003)

## Tests

Tests name the requirement they cover, for example `test_fr_api_003_default_step_gives_at_most_720_buckets`,
and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
