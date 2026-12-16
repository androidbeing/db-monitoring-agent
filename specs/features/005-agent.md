# Agent intelligence

Status: draft · Phase: Phase 2 (FR-AGT-001 to 003), Phase 3 (FR-AGT-004, 005) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As an operator, the agent tells me what is unusual and what to do about it, and I decide.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-AGT-001 | Detect anomalies against a learned baseline | For each key metric, flag values outside the seasonal baseline band (hour-of-week); needs 7 days of data before it fires; false positive rate is tracked | S |
| FR-AGT-002 | Generate recommendations from rule packs per engine | Each recommendation has a type, evidence (metric values, query ids), impact estimate and a suggested action; status: open, accepted, dismissed, done | S |
| FR-AGT-003 | Correlate related signals into one incident | Alerts on the same instance within 10 min are grouped into one incident with a timeline | C |
| FR-AGT-004 | Optional LLM summaries | When enabled, Gemini gives an incident or weekly digest a plain-language summary that cites the metrics it used; when disabled the system works fully without it | C |
| FR-AGT-005 | Ask the agent in natural language | Answers draw only on stored metrics and the read-only API; every answer lists its data sources | C |

Priority: M = must for MVP, S = should, C = could.

## Tasks

- [ ] Nightly hour-of-week baselines in the baseline table (FR-AGT-001)
- [ ] Track the false-positive rate from operator feedback (FR-AGT-001)
- [ ] PostgreSQL rule pack: unused indexes, bloat, idle-in-transaction sessions (FR-AGT-002)
- [ ] Group alerts on one instance within 10 min into an incident (FR-AGT-003)
- [ ] Gemini summaries behind the TextModel adapter, after the data-sharing ADR (FR-AGT-004)
- [ ] Ask-the-agent endpoint that cites its data sources (FR-AGT-005)

## Out of scope

- Any automatic change to a monitored database
- Small or local models, or AWS-hosted models (ADR 0007)

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
