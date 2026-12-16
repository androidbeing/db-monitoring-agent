# Inventory and onboarding

Status: draft · Phase: Phase 1 (FR-INV-001 to 003), Phase 3 (FR-INV-005) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As an admin, I register every database instance with its owner and apps, test its connection and grants, and find it again by environment, team, app or tag.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-INV-001 | Register a database instance with engine, host, port, database name, environment, owning team, tags and linked apps | POST /instances returns 201 with an id; the instance appears in GET /instances; required fields are validated with a 422 on error | M |
| FR-INV-002 | Test a connection and check privileges before saving | POST /instances/{id}/test returns connectivity, version and a list of missing grants within 10 s; an instance with write privileges beyond the allowed set is flagged | M |
| FR-INV-003 | Group instances by environment, team, app and tag | Fleet API and dashboard filter by each field; filters combine with AND | M |
| FR-INV-004 | Disable or remove an instance without losing history | Disabled instances stop being collected within one cycle; history stays queryable for the retention period | S |
| FR-INV-005 | Import instances in bulk from YAML or CSV | A file of 100 valid instances imports in under 30 s; invalid rows are reported by line | C |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [ ] Store instances in the agent store with SQLAlchemy and Alembic (in-memory today)
- [ ] Add POST /instances/{id}/test that runs the plugin's check_privileges within 10 s (FR-INV-002)
- [ ] Reject or flag logins with write privileges (FR-INV-002)
- [ ] Stop collection within one cycle when an instance is disabled (FR-INV-004)
- [ ] Bulk import from YAML or CSV with per-line errors (FR-INV-005)

## Out of scope

- Provisioning or changing monitored databases
- Storing passwords: only credential_ref values such as env:NAME

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
