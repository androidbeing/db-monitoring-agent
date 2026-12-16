# Collection

Status: draft · Phase: Phase 1 · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As an operator, I get fresh metrics from every instance on a schedule, without the agent ever loading a database or letting one slow instance delay the rest.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-COL-001 | Collect metrics per instance on a schedule per metric group | Default intervals: health 30 s, performance 60 s, capacity 15 min, inventory of objects 6 h; each is configurable per instance | M |
| FR-COL-002 | Bound every probe with a timeout and statement timeout | A probe that runs past its timeout (default 5 s) is cancelled, recorded as a failed sample and does not block other probes | M |
| FR-COL-003 | Mark an instance down when it cannot be reached | 3 consecutive failed health probes set status to red and raise an availability alert | M |
| FR-COL-004 | Limit load on monitored databases | At most 1 concurrent connection per instance per collector by default; collection queries use only catalog and statistics views | M |
| FR-COL-005 | Report collector health | GET /health/collector shows lag per instance; a cycle that runs over its interval is logged with the instance id | S |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [x] Wire CollectionScheduler to the instance registry and plugin registry (FR-COL-012, [PostgreSQL collector](008-postgresql-collector.md))
- [x] Write samples to the TimescaleDB store; compute counter rates at write time (FR-COL-006)
- [x] Track consecutive health failures and mark the instance down (FR-COL-003)
- [ ] Raise an availability alert when an instance goes down (needs FR-ALR-002)
- [x] Expose per-instance collector lag on GET /health/collector (FR-COL-005; the service records the last cycle)
- [ ] Lease table so several workers split instances by network zone (Phase 3)

## Out of scope

- Log parsing
- Host metrics from the database connection (they come from CloudWatch or a host agent)

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
