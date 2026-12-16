# DB monitoring agent spec

> Product spec for DB Sentinel, exported from the team's spec document on 2026-12-16.
> Feature specs in `specs/features/` and ADRs in `docs/adr/` refine it; when they disagree, the newer, more specific file wins.

## Overview

DB Sentinel (working name) is a read-only agent that watches every database our modules and apps use, flags problems before users notice them, and tells an operator what to do next. It is a FastAPI service that collects metrics through engine plugins, stores them as time series, detects anomalies, raises alerts and recommendations, and serves a Streamlit dashboard. This spec is the source of truth for spec-driven development: each requirement has an ID, and code, tests and ADRs reference those IDs.

### Goals

- **G1 One inventory:** every database instance, its engine, owning team and the apps that depend on it, in one registry.
- **G2 Health at a glance:** a green, amber or red status per instance, refreshed at least every 60 seconds.
- **G3 Performance insight:** latency, throughput, slow queries, locks and resource use, with history for trend and capacity work.
- **G4 Early warning:** threshold and anomaly alerts routed to the owning team, deduplicated and rate limited.
- **G5 Actionable advice:** ranked recommendations (missing index, bloat, connection pool pressure, replica lag) that a human reviews.
- **G6 Easy to extend:** a new engine is added by writing one plugin package, with no change to the core.
- **G7 Safe by design:** least-privilege, read-only credentials; the agent never changes a monitored database.

### Non-goals

- Running fixes on monitored databases (killing sessions, creating indexes, failover). The agent suggests; people act. A later phase may add opt-in, approved runbooks (see Agent behaviour).
- Replacing backup, high-availability or provisioning tools.
- Application performance monitoring (traces, app-level spans) beyond what the database itself reports.
- Being a general-purpose metrics platform for non-database systems.
- Query result inspection or data profiling of business tables.

## Users and use cases

Three roles use the agent; access is scoped by role and by team.

| Role | Who | What they need |
|---|---|---|
| Viewer | App developers, product owners | See the health of the databases their apps use, read alerts and recommendations |
| Operator | DBAs, SRE, on-call engineers | Everything a viewer sees, plus acknowledge and silence alerts, accept or dismiss recommendations, tune thresholds |
| Admin | Platform owners | Register instances and credentials, manage plugins, users, roles and alert channels |

### Key use cases

1. **UC1 Morning check:** an operator opens the fleet view and sees which instances are amber or red and why.
2. **UC2 Incident triage:** on-call gets an alert for high connection use, opens the instance page and sees the top sessions, blocking chains and recent slow queries for that window.
3. **UC3 Slow app investigation:** a developer filters by their app and checks whether query latency or locks rose when the app slowed down.
4. **UC4 Capacity planning:** an operator views 90 days of storage growth and gets a projected date for reaching 80% and 100% of capacity.
5. **UC5 Replication watch:** the agent alerts when replica lag passes a threshold or a replica stops applying changes.
6. **UC6 Tuning advice:** a weekly digest lists ranked recommendations (unused or missing indexes, table bloat, idle-in-transaction sessions) with evidence.
7. **UC7 Onboarding a database:** an admin registers a new instance, the agent tests the connection and privileges, and metrics appear within one collection cycle.
8. **UC8 Ask the agent (optional):** an operator asks in plain language, for example "why was orders-db slow at 10:15?", and gets a summary grounded in stored metrics.

## Functional requirements

Each requirement has a stable ID (FR-area-number). Tests name the ID they cover, for example `test_fr_col_002_timeout`. Priority: M = must for MVP, S = should, C = could.

### Inventory and onboarding

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-INV-001 | Register a database instance with engine, host, port, database name, environment, owning team, tags and linked apps | POST /instances returns 201 with an id; the instance appears in GET /instances; required fields are validated with a 422 on error | M |
| FR-INV-002 | Test a connection and check privileges before saving | POST /instances/{id}/test returns connectivity, version and a list of missing grants within 10 s; an instance with write privileges beyond the allowed set is flagged | M |
| FR-INV-003 | Group instances by environment, team, app and tag | Fleet API and dashboard filter by each field; filters combine with AND | M |
| FR-INV-004 | Disable or remove an instance without losing history | Disabled instances stop being collected within one cycle; history stays queryable for the retention period | S |
| FR-INV-005 | Import instances in bulk from YAML or CSV | A file of 100 valid instances imports in under 30 s; invalid rows are reported by line | C |

### Collection

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-COL-001 | Collect metrics per instance on a schedule per metric group | Default intervals: health 30 s, performance 60 s, capacity 15 min, inventory of objects 6 h; each is configurable per instance | M |
| FR-COL-002 | Bound every probe with a timeout and statement timeout | A probe that runs past its timeout (default 5 s) is cancelled, recorded as a failed sample and does not block other probes | M |
| FR-COL-003 | Mark an instance down when it cannot be reached | 3 consecutive failed health probes set status to red and raise an availability alert | M |
| FR-COL-004 | Limit load on monitored databases | At most 1 concurrent connection per instance per collector by default; collection queries use only catalog and statistics views | M |
| FR-COL-005 | Report collector health | GET /health/collector shows lag per instance; a cycle that runs over its interval is logged with the instance id | S |

### Health status

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-HLT-001 | Compute a status (green, amber, red, unknown) per instance from rules | Status changes within one health cycle of a rule being met; the reason lists the rules that fired | M |
| FR-HLT-002 | Compute a health score from 0 to 100 | Score is a weighted mix of availability, saturation, error and latency signals; weights live in config and the formula is in an ADR | S |

### Alerting

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-ALR-001 | Define threshold rules per metric with warning and critical levels and a duration | A rule fires only when the condition holds for the full duration; rules can be global, per tag or per instance, most specific wins | M |
| FR-ALR-002 | Alert lifecycle: firing, acknowledged, silenced, resolved | Every state change is stored with who and when; a resolved alert records its duration | M |
| FR-ALR-003 | Deduplicate and rate limit notifications | The same alert key notifies at most once per 15 min while firing; a flapping alert is grouped | M |
| FR-ALR-004 | Route notifications through pluggable channels | Email over SMTP is the MVP channel; others are added later as channel plugins; routing by team and severity | M |
| FR-ALR-005 | Maintenance windows | Alerts for an instance in a window are stored but not sent | S |

### Agent intelligence

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-AGT-001 | Detect anomalies against a learned baseline | For each key metric, flag values outside the seasonal baseline band (hour-of-week); needs 7 days of data before it fires; false positive rate is tracked | S |
| FR-AGT-002 | Generate recommendations from rule packs per engine | Each recommendation has a type, evidence (metric values, query ids), impact estimate and a suggested action; status: open, accepted, dismissed, done | S |
| FR-AGT-003 | Correlate related signals into one incident | Alerts on the same instance within 10 min are grouped into one incident with a timeline | C |
| FR-AGT-004 | Optional LLM summaries | When enabled, Gemini gives an incident or weekly digest a plain-language summary that cites the metrics it used; when disabled the system works fully without it | C |
| FR-AGT-005 | Ask the agent in natural language | Answers draw only on stored metrics and the read-only API; every answer lists its data sources | C |

### Dashboard

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-UI-001 | Fleet overview | Shows every instance with status, score, engine, environment and open alerts; loads in under 3 s for 500 instances | M |
| FR-UI-002 | Instance detail | Time-series charts for each metric group with a time picker (1 h to 90 d); top queries and sessions tables | M |
| FR-UI-003 | Alerts and recommendations views | List, filter, acknowledge, silence, accept and dismiss, per role | M |
| FR-UI-004 | Admin pages | Manage instances, credentials references, rules, channels, users and plugins | S |

### Reporting and API

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-API-001 | Every dashboard feature is available through the REST API | OpenAPI schema is published at /docs; the dashboard uses only the public API | M |
| FR-API-002 | Export metrics | Prometheus-format /metrics endpoint for the agent's own metrics and, optionally, collected metrics | S |
| FR-RPT-001 | Weekly digest per team | Lists status changes, top alerts, capacity forecasts and open recommendations; sent through the team's channel | C |

## Metrics catalog

The core defines engine-neutral metric names; each plugin maps them to its engine's catalog and statistics views. A plugin may also emit engine-specific metrics under its own prefix (for example `pg.autovacuum_runs`). PostgreSQL and SQL Server are the first engines; other sources below are examples for later plugins.

| Group | Metric (neutral name) | Unit | Default interval | How it is gathered (examples) |
|---|---|---|---|---|
| Health | `up` | 0 or 1 | 30 s | Connect and run a trivial query (`SELECT 1`, `db.adminCommand({ping:1})`) within the timeout |
| Health | `probe_latency_ms` | ms | 30 s | Round-trip time of the health probe from the collector |
| Health | `uptime_s`, `version` | s, text | 15 min | Server start time and version from system functions or status commands |
| Connections | `connections_active`, `connections_idle`, `connections_max` | count | 60 s | PostgreSQL `pg_stat_activity` and `max_connections`; MySQL `SHOW GLOBAL STATUS` Threads_connected; SQL Server `sys.dm_exec_sessions` |
| Connections | `connections_used_pct` | % | 60 s | Derived: active plus idle over max |
| Connections | `idle_in_txn_count`, `longest_txn_s` | count, s | 60 s | Session views filtered by state and transaction start time |
| Throughput | `transactions_per_s`, `queries_per_s` | per s | 60 s | Rate of cumulative counters (commits plus rollbacks, Questions, Batch Requests/sec) |
| Throughput | `rows_read_per_s`, `rows_written_per_s` | per s | 60 s | Rate of tuple or row counters from database statistics views |
| Latency | `query_latency_p50_ms`, `p95`, `p99` | ms | 60 s | From statement statistics (`pg_stat_statements`, `performance_schema` digests, Query Store), weighted by calls in the interval |
| Queries | `top_queries` | list | 5 min | Top 20 normalised statements by total time, calls, mean time and rows; query text is fingerprinted, literals removed |
| Queries | `slow_queries_count` | count | 60 s | Statements over a configurable threshold (default 1 s) in the interval |
| Locks | `lock_waits`, `blocked_sessions`, `deadlocks_total` | count | 60 s | Lock views (`pg_locks`, `performance_schema.data_lock_waits`, `sys.dm_tran_locks`) and deadlock counters |
| Locks | `blocking_chains` | list | 60 s | Root blocker, waiters and wait time, captured only when blocked sessions exist |
| Cache and I/O | `cache_hit_ratio` | % | 60 s | Buffer hits over hits plus reads (`pg_stat_database`, InnoDB buffer pool status, page life expectancy) |
| Cache and I/O | `temp_bytes_per_s`, `disk_reads_per_s` | bytes or per s | 60 s | Temp file and physical read counters |
| Replication | `replica_lag_s`, `replica_lag_bytes` | s, bytes | 30 s | `pg_stat_replication` and `pg_last_xact_replay_timestamp()`; MySQL replica status Seconds_Behind_Source; SQL Server AG DMVs; MongoDB `rs.status()` optime |
| Replication | `replication_state` | enum | 30 s | Streaming, catching up, stopped or error, from the same views |
| Capacity | `db_size_bytes`, `table_size_bytes` (top 50) | bytes | 15 min | Size functions or information schema |
| Capacity | `storage_used_pct`, `days_to_full` | %, days | 15 min | Used over allocated storage where the engine or cloud API reports it; `days_to_full` is a linear forecast over 30 days |
| Maintenance | `bloat_ratio`, `dead_rows`, `last_vacuum_or_analyze_age_s` | ratio, count, s | 6 h | Engine statistics views (for example `pg_stat_user_tables`); skipped where the engine has no equivalent |
| Maintenance | `unused_indexes`, `missing_index_hints` | list | 6 h | Index usage statistics and engine index hints (for example `sys.dm_db_missing_index_details`) |
| Errors | `errors_per_s`, `rollback_ratio` | per s, % | 60 s | Error and rollback counters; log parsing is out of scope for MVP |
| Backups | `last_backup_age_s` | s | 1 h | Optional: read from the engine's backup history or the backup tool's API when a plugin supports it |
| Host | `cpu_pct`, `memory_pct`, `disk_iops` | %, per s | 60 s | Amazon CloudWatch and the RDS API for RDS instances; an optional host agent or OS query for on-premises servers; not gathered from the database connection |

Cumulative counters are stored raw and the rate is computed at write time. A counter reset (server restart) produces a gap, not a negative rate.

## Agent behaviour and human in the loop

The agent observes and advises on its own, and every action that touches a monitored database or reaches people outside the on-call route needs a human. It runs one loop per instance on every evaluation tick (default 60 s):

1. **Observe:** read the latest samples written by the collectors.
2. **Evaluate:** apply threshold rules, then baseline anomaly checks, then engine rule packs.
3. **Decide:** open, update or resolve alerts and incidents; create or refresh recommendations; recompute status and score.
4. **Notify:** send new or escalated alerts through routed channels, within dedup and rate limits.
5. **Learn:** update baselines nightly; record operator feedback (acknowledged, dismissed as noise, accepted) to tune rules.

### What the agent does on its own and what needs a person

| Capability | Agent does automatically | Human decides |
|---|---|---|
| Threshold alerts | Fires, deduplicates, routes and resolves | Defines and tunes rules; acknowledges and silences |
| Anomaly detection | Flags deviations from the hour-of-week baseline with a confidence score | Marks a flag as real or noise; that feedback adjusts sensitivity |
| Incident grouping | Groups related alerts into one incident with a timeline | Confirms root cause, closes the incident |
| Recommendations | Generates, ranks by estimated impact, attaches evidence and a suggested action (for example a `CREATE INDEX` statement as text) | Accepts, dismisses or schedules; runs any change through their own change process |
| Capacity forecasts | Projects days to 80% and 100% full | Plans storage or archiving |
| LLM summaries (optional) | Writes a plain-language summary from stored metrics only, citing each figure | Reads and acts; can turn the feature off per team |
| Remediation | Never in MVP | A later, opt-in phase may let an operator approve a named runbook (for example cancel one query) per incident, with audit |

### Anomaly detection approach

- Baseline per metric and instance: median and median absolute deviation per hour-of-week bucket over the last 4 weeks.
- A point is anomalous when it is more than k MADs from the median (k = 4 by default) for at least 3 consecutive samples.
- Detectors are pluggable (`AnomalyDetector` interface) so a seasonal model or an external service can replace the default later, chosen in an ADR.

### Language model use (optional, off by default)

- No small or local model is planned. The first provider is Google Gemini, called with an API key that is stored in AWS Secrets Manager like any other secret.
- The core has no hard dependency on any model: a `TextModel` adapter interface with one implementation per provider, chosen in config. Gemini is the only provider.
- The model gets an aggregated, redacted context (metric values, query fingerprints, no query literals, no hostnames unless allowed) and returns text only. It has no tools that write anywhere.
- Because Gemini is a hosted service, an ADR records what data may be sent and the redaction rules before the feature is turned on.
- Every summary stores the prompt context id and the model used, so an answer can be traced back to its data.

## Architecture

One Python codebase ships two deployables: a FastAPI service (API, scheduler, collectors, evaluator, notifier) and a Streamlit dashboard that talks to the service only through its REST API. Monitored databases are reached through engine plugins over read-only connections; the agent's own state lives in a separate store.

```mermaid
flowchart LR
  dash["Streamlit dashboard<br/>REST API only"] --> api
  secrets["AWS Secrets Manager<br/>env vars until deployed"] --> col
  subgraph svc["DB Sentinel service (FastAPI)"]
    api["REST API<br/>auth, roles, OpenAPI"]
    col["Scheduler and collectors<br/>timed probes via engine plugins"]
    eva["Agent evaluator<br/>rules, anomalies, recommendations,<br/>status, score, incidents"]
    notif["Notifier<br/>routing, dedup, rate limits"]
    col --> eva --> notif
  end
  col --> mon["Monitored databases<br/>RDS and on-premises"]
  eva -.-> llm["LLM (optional)<br/>Gemini only"]
  notif --> chan["Alert channels<br/>email (SMTP) in MVP"]
  svc <--> store[("Agent store<br/>PostgreSQL + TimescaleDB")]
```


The dashboard and the agent never share a database connection: everything the dashboard shows comes through the REST API, and only the collectors talk to monitored databases.

### Components

- **API (FastAPI):** REST endpoints, OpenAPI docs, auth, request validation with Pydantic v2 models.
- **Scheduler:** assigns collection jobs per instance and metric group; APScheduler in single-process mode, a lease table in the metadata store when several workers run.
- **Collectors:** async workers that call plugin probes with timeouts and write samples. One connection pool per instance, size 1 by default.
- **Plugin registry:** discovers engine plugins through Python entry points (`dbsentinel.engines`) and exposes their capabilities.
- **Evaluator:** the agent loop (rules, anomaly detectors, recommendation packs, status and score).
- **Notifier:** routes alerts to channel plugins (`dbsentinel.channels`) with dedup, rate limits and maintenance windows.
- **Secrets provider:** resolves credential references at connect time (environment variables now; AWS Secrets Manager once deployed).
- **Storage:** a metadata store (instances, rules, alerts, users, audit) and a time-series store for samples. Default: PostgreSQL with the TimescaleDB extension for both, behind a `MetricStore` interface so another backend can be added.
- **LLM adapter (optional):** a narrow interface that turns aggregated context into text; Gemini through an API key is the only provider.
- **Dashboard (Streamlit):** multipage app; a typed API client; charts with Plotly; caching with `st.cache_data` keyed on query and time range.

### Runtime modes

Monitored databases sit in three places: Amazon RDS in the cloud, Amazon RDS on Outposts, and plain on-premises servers. The agent itself runs both in AWS and on-premises. Workers can be tagged by network zone, so a worker inside each network collects only the instances it can reach, and all workers write to one agent store.

| Mode | Processes | When to use |
|---|---|---|
| Dev | `api` (with in-process scheduler and collectors), `dashboard`, `store` via Docker Compose | Local work and demos |
| Standard | `api` replicas, `worker` replicas (scheduler plus collectors plus evaluator), `dashboard`, self-managed PostgreSQL with TimescaleDB (Amazon RDS does not offer that extension) | Production up to roughly 500 instances, to be confirmed by load tests |

### Tech stack

| Concern | Choice | Notes |
|---|---|---|
| Language | Python 3.12 | Type hints everywhere, `mypy --strict` in CI |
| API | FastAPI, Uvicorn, Pydantic v2 | Async endpoints |
| ORM and migrations | SQLAlchemy 2.0 (async), Alembic | Metadata store only |
| Scheduling | APScheduler 3 | Swappable later if a queue is needed (ADR) |
| DB drivers | Per plugin, for example asyncpg, aiomysql, pyodbc, motor | Installed as plugin extras |
| Dashboard | Streamlit, Plotly, httpx | No direct DB access |
| Packaging | uv, pyproject.toml, Docker | One image, two entry points |
| Testing | pytest, pytest-asyncio, testcontainers, Schemathesis | Contract tests from the OpenAPI schema |
| Observability of the agent | structlog JSON logs, Prometheus metrics, OpenTelemetry traces | The agent monitors itself |

## Data model

The metadata store holds configuration and state in normal tables; samples go to one narrow hypertable so new metrics need no schema change.

| Entity | Key fields | Notes |
|---|---|---|
| `team` | id, name, channel_routes | Owns instances and receives alerts |
| `app` | id, name, team_id | Modules and apps that use databases |
| `instance` | id, name, engine, host, port, database, environment, team_id, tags (jsonb), credential_ref, collection_config (jsonb), enabled, created_at | `credential_ref` points into the secrets provider, never a password |
| `instance_app` | instance_id, app_id | Many-to-many link |
| `metric_def` | name, group, unit, kind (gauge, counter, list), description, engines | Seeded from plugins at startup |
| `sample` | time, instance_id, metric, value (double), labels (jsonb) | Hypertable partitioned by time; compressed after 7 days |
| `sample_rollup_5m`, `sample_rollup_1h` | time bucket, instance_id, metric, min, max, avg, p95 | Continuous aggregates for long ranges |
| `snapshot` | time, instance_id, kind (top_queries, blocking_chain, sessions), payload (jsonb) | List-type data; query text stored as fingerprint plus normalised text |
| `instance_status` | instance_id, status, score, reasons (jsonb), updated_at | One row per instance, current state |
| `alert_rule` | id, scope (global, tag, instance), metric, operator, warn, crit, for_s, enabled | Most specific scope wins |
| `alert` | id, rule_id or detector, instance_id, severity, state, started_at, acked_by, resolved_at, dedup_key | Lifecycle per FR-ALR-002 |
| `incident` | id, instance_id, alert_ids, opened_at, closed_at, summary | Grouped alerts (FR-AGT-003) |
| `recommendation` | id, instance_id, type, evidence (jsonb), impact, suggested_action, status, decided_by | Status per FR-AGT-002 |
| `baseline` | instance_id, metric, how_bucket, median, mad, updated_at | For the default anomaly detector |
| `maintenance_window` | id, instance_id or tag, starts_at, ends_at, reason | FR-ALR-005 |
| `user`, `role_binding` | id, email, role, team scope | Viewer, operator, admin |
| `audit_event` | time, actor, action, target, before, after | Every write through the API |

### Retention defaults

Retention periods and whether query text is kept are configurable per data type and environment; the values below are defaults.

| Data | Kept for |
|---|---|
| Raw samples | 14 days |
| 5 minute rollups | 90 days |
| 1 hour rollups | 2 years |
| Snapshots | 30 days |
| Alerts, incidents, recommendations, audit | 2 years |

## Engine plugin design

An engine is supported by one installable package that implements the `EnginePlugin` protocol and registers itself under the `dbsentinel.engines` entry point. The core never imports a driver directly.

```python
class EnginePlugin(Protocol):
    name: str  # "postgresql", "mysql", ...
    version: str
    capabilities: set[
        Capability
    ]  # HEALTH, CONNECTIONS, QUERIES, LOCKS, REPLICATION, CAPACITY, MAINTENANCE

    def config_schema(self) -> type[BaseModel]: ...  # engine-specific connection fields
    async def connect(self, cfg: InstanceConfig, secret: Secret) -> Connection: ...
    async def check_privileges(self, conn: Connection) -> PrivilegeReport: ...
    def probes(self) -> list[Probe]: ...  # one per metric group
    def metric_map(self) -> dict[str, MetricDef]: ...  # neutral name -> engine metric
    def rule_pack(self) -> list[RecommendationRule]: ...  # engine advice rules


class Probe(Protocol):
    group: MetricGroup
    default_interval_s: int

    async def collect(self, conn: Connection, ctx: ProbeContext) -> list[Sample | Snapshot]: ...
```

### Rules for plugins

- Probes run only read queries against catalog and statistics views, each with a statement timeout.
- A probe that needs an optional extension or permission (for example `pg_stat_statements`) declares it; a missing one shows as a capability gap on the instance, not an error.
- Plugins report the engine versions they support; an unsupported version is flagged on registration.
- Each plugin ships fixtures and a contract test suite (`tests/contract/test_engine_plugin.py`) that every plugin must pass, run against a real engine container with testcontainers.
- Channel plugins (`dbsentinel.channels`) and anomaly detectors (`dbsentinel.detectors`) follow the same entry point pattern.

### Adding an engine (checklist)

1. Write `specs/engines/<engine>.md` mapping each neutral metric to its source, with gaps listed.
2. Create `plugins/dbsentinel-<engine>/` from the plugin template.
3. Implement `connect`, `check_privileges` and probes; pass the contract suite.
4. Add a recommendation rule pack with at least the engine's top three checks.
5. Document the least-privilege grant script for the engine.

First plugins: PostgreSQL 18 (asyncpg) in Phase 1 and SQL Server 2025 (aioodbc over the Microsoft ODBC driver) in Phase 2, each tested against self-hosted containers and against Amazon RDS. Other engines, such as MySQL or MongoDB, follow only when needed.

## REST API

All endpoints are under `/api/v1`, return JSON, and are described in the generated OpenAPI schema. List endpoints use cursor pagination (`?cursor=&limit=`, max 500). Time ranges use ISO 8601 `from` and `to`; the server picks raw data or a rollup by range length.

| Method and path | Purpose | Min role | Covers |
|---|---|---|---|
| `GET /health`, `GET /health/collector` | Liveness, readiness, collector lag | none, admin | FR-COL-005 |
| `GET /instances` | List with filters (engine, env, team, app, tag, status) | viewer | FR-INV-003 |
| `POST /instances` | Register an instance | admin | FR-INV-001 |
| `GET`, `PATCH`, `DELETE /instances/{id}` | Read, update, disable | viewer, admin, admin | FR-INV-004 |
| `POST /instances/{id}/test` | Connectivity and privilege check | admin | FR-INV-002 |
| `POST /instances/import` | Bulk import | admin | FR-INV-005 |
| `GET /fleet/summary` | Counts by status, engine, environment | viewer | FR-UI-001 |
| `GET /instances/{id}/status` | Current status, score and reasons | viewer | FR-HLT-001 |
| `GET /instances/{id}/metrics?names=&from=&to=&step=` | Time series | viewer | FR-UI-002 |
| `GET /instances/{id}/snapshots/{kind}?at=` | Top queries, sessions, blocking chains | viewer | FR-UI-002 |
| `GET /metrics/catalog` | Metric definitions and which engines support them | viewer |  |
| `GET`, `POST`, `PATCH /alert-rules` | Manage rules | viewer, operator, operator | FR-ALR-001 |
| `GET /alerts`, `POST /alerts/{id}/ack`, `POST /alerts/{id}/silence` | Alert list and lifecycle | viewer, operator, operator | FR-ALR-002 |
| `GET /incidents`, `GET /incidents/{id}` | Grouped incidents with timeline | viewer | FR-AGT-003 |
| `GET /recommendations`, `POST /recommendations/{id}/decision` | List and accept, dismiss or mark done | viewer, operator | FR-AGT-002 |
| `GET`, `POST /maintenance-windows` | Maintenance windows | viewer, operator | FR-ALR-005 |
| `GET`, `POST /channels`, `POST /channels/{id}/test` | Notification channels | admin | FR-ALR-004 |
| `POST /agent/ask` | Natural-language question, answered from stored data | viewer | FR-AGT-005 |
| `GET /plugins` | Installed engine, channel and detector plugins | admin |  |
| `GET /audit` | Audit log | admin |  |
| `GET /metrics` (root) | Prometheus exposition | scrape token | FR-API-002 |

Errors follow RFC 9457 problem details. Breaking changes need a new version prefix and an ADR.

## Security

The agent holds credentials to many databases, so it is treated as a high-value system: read-only access, no stored passwords, and every action audited.

### Access to monitored databases

- Each instance uses a dedicated monitoring login with only the grants its plugin documents (for example PostgreSQL `pg_monitor`; MySQL `PROCESS`, `REPLICATION CLIENT` and `SELECT` on `performance_schema`; SQL Server `VIEW SERVER STATE`).
- FR-INV-002 rejects or flags a login that can write to user data or change schema.
- Sessions set read-only mode where the engine supports it, plus a statement timeout and a low priority or resource group where available.
- Connections use TLS; certificate verification is on by default and can be relaxed per instance only by an admin, with an audit entry.

### Secrets

- The metadata store holds a `credential_ref` (for example `vault:kv/db/orders-prod` or `env:ORDERS_DB_DSN`), never the secret.
- A `SecretProvider` interface resolves refs at connect time. Phase 1 ships the environment-variable provider; an AWS Secrets Manager provider is added before production deployment.
- Secrets are never logged, returned by the API or sent to an LLM; a log filter redacts DSNs and passwords as a second guard.

### Access to the agent

- API auth: the API issues its own JWT bearer tokens (short-lived access token plus refresh token) for local user accounts with hashed passwords, and scoped API tokens for automation. An external sign-on provider can be added later behind the same token checks.
- Role-based access (viewer, operator, admin) with optional team scoping, enforced in a FastAPI dependency on every route.
- The Streamlit dashboard signs users in through the API's token endpoint and forwards the JWT on every call; it has no database credentials of its own.
- CORS limited to the dashboard origin; rate limits on auth and `/agent/ask`.

### Data handling

- Query text is stored normalised, with literals removed, so customer data does not land in the metrics store. A config option can store only the fingerprint instead.
- Audit log for every write: who, what, before and after.
- Dependencies pinned and scanned (pip-audit, Trivy for the image) in CI; secrets scanning on every push.
- The repository is public and includes this architecture, so it holds no real hostnames, credentials or company data; examples use placeholders.

## Non-functional requirements

Targets below are starting points for MVP and will be revised once the fleet size is known (see Open questions).

| ID | Area | Requirement | How it is verified |
|---|---|---|---|
| NFR-001 | Overhead on monitored DBs | Collection adds under 1% CPU and at most 1 connection per instance per worker | Load test against an engine container with and without the agent |
| NFR-002 | Scale | One standard deployment handles 500 instances at default intervals; workers scale horizontally | Load test with simulated instances |
| NFR-003 | Freshness | Health status is at most 90 s old for 99% of instances | Collector lag metric and alert |
| NFR-004 | Alert latency | A threshold breach notifies within 2 min of the condition's duration ending | End-to-end test with a fake channel |
| NFR-005 | API performance | p95 under 300 ms for status and list endpoints; under 1 s for 24 h metric queries | Benchmarks in CI on a seeded store |
| NFR-006 | Dashboard | Fleet page renders in under 3 s for 500 instances | Playwright timing test |
| NFR-007 | Availability of the agent | 99.5% monthly for API and alerting; a worker crash loses at most one cycle | Health checks, restart policy, chaos test |
| NFR-008 | Isolation | One slow or unreachable instance never delays others | Test with a blackholed host |
| NFR-009 | Security | No secrets in logs, API responses or the repo | Log redaction tests, secret scanning |
| NFR-010 | Maintainability | 85% line coverage on core; every FR has at least one test that names it | Coverage report and a traceability check script |
| NFR-011 | Portability | Runs from one Docker image on any Linux host or Kubernetes | Compose and Helm smoke tests |
| NFR-012 | Self-observability | The agent exports its own metrics, logs and traces | Dashboards for collector lag, probe errors, notifier failures |

## Repo layout and spec-driven workflow

Specs live next to the code and change first: a pull request that changes behaviour updates the spec and its tests in the same change.

```text
db-monitoring-agent/
├── README.md
├── CONTRIBUTING.md                # the spec-driven workflow below
├── pyproject.toml                 # uv workspace: core, dashboard, plugins
├── docker-compose.yml             # api, worker, dashboard, store, sample engines
├── specs/
│   ├── 000-product-spec.md        # this document, exported
│   ├── features/
│   │   ├── 001-inventory.md       # FR-INV-*
│   │   ├── 002-collection.md      # FR-COL-*
│   │   ├── 003-health-status.md
│   │   ├── 004-alerting.md
│   │   ├── 005-agent.md
│   │   └── 006-dashboard.md
│   ├── engines/                   # one metric map per engine
│   ├── api/openapi.yaml           # contract, checked against the generated schema
│   └── traceability.yaml          # FR id -> modules, tests
├── docs/
│   ├── adr/                       # 0001-record-architecture-decisions.md, ...
│   └── runbooks/
├── src/dbsentinel/
│   ├── api/                       # routers, deps, auth, schemas
│   ├── core/                      # config, logging, security, secrets
│   ├── domain/                    # entities, rules, status, scoring
│   ├── collectors/                # scheduler, workers, probe runner
│   ├── agent/                     # evaluator, anomaly, recommendations, incidents, llm
│   ├── notify/                    # router, dedup, channel interface
│   ├── storage/                   # metadata repo, metric store, migrations
│   └── plugins/                   # protocols and registry
├── dashboard/
│   ├── app.py
│   ├── pages/                     # 1_Fleet.py, 2_Instance.py, 3_Alerts.py, 4_Recommendations.py, 5_Admin.py
│   └── client.py                  # typed API client
├── plugins/
│   ├── dbsentinel-postgresql/     # example first plugin
│   └── _template/
├── tests/
│   ├── unit/
│   ├── integration/               # testcontainers per engine
│   ├── contract/                  # API schema tests, plugin contract suite
│   └── e2e/                       # dashboard with Playwright
└── .github/workflows/             # lint, type check, tests, traceability, security scans
```

### Workflow for each change

1. **Specify:** write or update a feature spec in `specs/features/` with user story, FR ids, acceptance criteria and out-of-scope notes. Open it as a pull request for review.
2. **Decide:** record any design choice with alternatives in an ADR under `docs/adr/`.
3. **Plan:** break the feature into tasks in the spec's Tasks section, each linked to FR ids.
4. **Test first:** write failing tests named after the FR ids from the acceptance criteria.
5. **Implement:** make the tests pass; keep the OpenAPI contract in step.
6. **Verify:** CI runs lint (ruff), types (mypy), tests, coverage and a traceability check that fails if an M-priority FR has no test.
7. **Close:** mark the FR as done in `traceability.yaml` and update the changelog.

Seed ADRs: 0001 record decisions, 0002 metric storage on TimescaleDB, 0003 plugin discovery by entry points, 0004 scheduling with APScheduler and leases, 0005 auth with self-issued JWTs, 0006 default anomaly detector.

## Phased milestones

Four phases, each closed by a gate; dates are set once the open questions are answered and the team size is known.

```mermaid
flowchart TB
  p0["Phase 0: Foundations<br/>repo, CI, specs, seed ADRs, plugin template, Compose dev stack,<br/>metadata store, migrations, auth skeleton, health endpoints, traceability check"]
  g0{{"Gate: CI green on an empty app; ADRs 0001 to 0004 accepted"}}
  p1["Phase 1: MVP and pilot on PostgreSQL 18<br/>FR-INV-001..003, FR-COL, FR-HLT-001, FR-ALR-001..004 (email),<br/>dashboard fleet, instance and alerts pages, PostgreSQL plugin"]
  g1{{"Gate: pilot databases monitored for 2 weeks; every must-have FR has a passing test"}}
  p2["Phase 2: Agent intelligence and SQL Server<br/>FR-AGT-001, 002, 003, FR-ALR-005, FR-HLT-002,<br/>SQL Server 2025 plugin, AWS Secrets Manager provider, weekly digest"]
  g2{{"Gate: false-positive rate tracked; operators decide on recommendations in the dashboard"}}
  p3["Phase 3: Scale and extend<br/>multi-worker leases, load tests (NFR-002), Gemini summaries and ask-the-agent<br/>(FR-AGT-004, 005), admin pages, bulk import, Prometheus export, runbook review"]
  p0 --> g0 --> p1 --> g1 --> p2 --> g2 --> p3
```


Phase 1 is the one to protect: the PostgreSQL pilot, monitored end to end with email alerts and a dashboard, proves the plugin contract before SQL Server and smarter agent features are added.

## Decisions

These decisions were recorded on 2026-12-16 and override any earlier example in this spec. Each one has an ADR in `docs/adr/`.

| Topic | Decision in this spec |
|---|---|
| Engines and versions | PostgreSQL 18 and SQL Server 2025 only (major version 17), 10 to 20 instances of each today. The 500-instance targets elsewhere in this spec are headroom. |
| Where they run | Amazon RDS in the cloud, Amazon RDS on Outposts, and plain on-premises servers. Collectors need network routes to all three. |
| Agent hosting | The agent runs in AWS and on-premises: one worker group per network zone, all writing to one agent store. |
| Alert channel | Email over SMTP is the only channel in the MVP. |
| Agent store | PostgreSQL with TimescaleDB. Amazon RDS does not offer the TimescaleDB extension, so the store runs self-managed (container, VM or on-premises) or on Timescale's own cloud. |
| Auth and secrets | The API issues its own JWTs. Database credentials come from environment variables for now and from AWS Secrets Manager once deployed. |
| Existing monitoring tools | Nothing to feed or avoid; the agent is the main database monitoring tool. Prometheus export stays a later should-have. |
| Language model | Gemini is the only provider: no small or local model and no AWS-hosted model. It is called with an API key kept in AWS Secrets Manager. Off by default. |
| Retention and compliance | Retention periods and query-text storage are config options; the values in Data model are defaults. |
| Pilot | The pilot runs on PostgreSQL in Phase 1. The SQL Server plugin follows in Phase 2. |
| Pilot owners | The Monitoring team owns the PostgreSQL pilot databases: it receives their alerts and signs off on connecting each one. |
| Repo visibility | Public GitHub repo, including this architecture. No real hostnames, credentials or company data go in it. |

### Still open

- Nothing from the first round of questions. New ones go in `specs/open-questions.md`.
