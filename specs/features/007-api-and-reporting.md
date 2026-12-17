# REST API and reporting

Status: draft · Phase: Phase 1 (FR-API-001), Phase 3 (FR-API-002, FR-RPT-001) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As an integrator, everything the dashboard does is in the REST API, and teams get a weekly digest.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-API-001 | Every dashboard feature is available through the REST API | OpenAPI schema is published at /docs; the dashboard uses only the public API | M |
| FR-API-002 | Export metrics | Prometheus-format /metrics endpoint for the agent's own metrics and, optionally, collected metrics | S |
| FR-API-003 | Metric time series | See [instance detail](010-instance-detail.md) | M |
| FR-API-004 | Snapshots | See [instance detail](010-instance-detail.md) | M |
| FR-API-005 | Metric catalog | See [instance detail](010-instance-detail.md) | S |
| FR-RPT-001 | Weekly digest per team | Lists status changes, top alerts, capacity forecasts and open recommendations; sent through the team's channel | C |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [ ] Commit specs/api/openapi.yaml and check it against the generated schema in CI
- [ ] Cursor pagination on list endpoints (ISO 8601 time ranges on metric endpoints are in [instance detail](010-instance-detail.md))
- [ ] Prometheus /metrics endpoint (FR-API-002)
- [ ] Weekly digest per team by email (FR-RPT-001)

## Out of scope

- Breaking changes without a new version prefix and an ADR

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
