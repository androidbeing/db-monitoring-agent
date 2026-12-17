# Dashboard

Status: draft · Phase: Phase 1 (FR-UI-001 to 003), Phase 3 (FR-UI-004) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As a viewer, operator or admin, I use one Streamlit app that shows the fleet, each instance, alerts and recommendations, using only the REST API.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-UI-001 | Fleet overview | Shows every instance with status, score, engine, environment and open alerts; loads in under 3 s for 500 instances | M |
| FR-UI-002 | Instance detail | Time-series charts for each metric group with a time picker (1 h to 90 d); top queries and sessions tables | M |
| FR-UI-003 | Alerts and recommendations views | List, filter, acknowledge, silence, accept and dismiss, per role | M |
| FR-UI-004 | Admin pages | Manage instances, credentials references, rules, channels, users and plugins | S |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [ ] Fleet page with status, score, engine, environment and open alerts; under 3 s for 500 instances (FR-UI-001)
- [x] Instance page with Plotly charts per metric group and a 1 h to 90 d picker (FR-UI-002), refined in [instance detail](010-instance-detail.md)
- [ ] Alerts and recommendations pages with role-aware actions (FR-UI-003)
- [ ] Admin pages (FR-UI-004)
- [ ] Playwright timing test (NFR-006)

## Out of scope

- Direct database access from the dashboard

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
