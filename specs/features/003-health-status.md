# Health status

Status: draft · Phase: Phase 1 (FR-HLT-001), Phase 2 (FR-HLT-002) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As anyone looking at the fleet, I see a green, amber, red or unknown status per instance, with the reasons behind it.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-HLT-001 | Compute a status (green, amber, red, unknown) per instance from rules | Status changes within one health cycle of a rule being met; the reason lists the rules that fired | M |
| FR-HLT-002 | Compute a health score from 0 to 100 | Score is a weighted mix of availability, saturation, error and latency signals; weights live in config and the formula is in an ADR | S |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [ ] Move status rules to config with per-tag and per-instance overrides
- [ ] Persist instance_status and recompute on every health cycle
- [ ] Health score 0 to 100 with weights in config, formula in an ADR (FR-HLT-002)

## Out of scope

- Per-app health rollups (later)

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
