# Alerting

Status: draft · Phase: Phase 1 (FR-ALR-001 to 004), Phase 2 (FR-ALR-005) · Source: [product spec](../000-product-spec.md#functional-requirements)

## User story

As on-call, I get one email per real problem, routed to my team, and I can acknowledge or silence it.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-ALR-001 | Define threshold rules per metric with warning and critical levels and a duration | A rule fires only when the condition holds for the full duration; rules can be global, per tag or per instance, most specific wins | M |
| FR-ALR-002 | Alert lifecycle: firing, acknowledged, silenced, resolved | Every state change is stored with who and when; a resolved alert records its duration | M |
| FR-ALR-003 | Deduplicate and rate limit notifications | The same alert key notifies at most once per 15 min while firing; a flapping alert is grouped | M |
| FR-ALR-004 | Route notifications through pluggable channels | Email over SMTP is the MVP channel; others are added later as channel plugins; routing by team and severity | M |
| FR-ALR-005 | Maintenance windows | Alerts for an instance in a window are stored but not sent | S |

Priority: M = must for MVP, S = should, C = could.

## Pilot routing

During the Phase 1 pilot, alerts for every PostgreSQL pilot database route to the Monitoring
team, which also signs off on connecting each database (see the product spec's Decisions).

## Refined by

[Alert engine with email](009-alert-engine.md) gives the detailed acceptance criteria for
FR-ALR-001 to FR-ALR-004 and adds FR-ALR-006 (availability alert), FR-ALR-007 (alert and rule API)
and FR-ALR-008 (evaluation loop).

## Tasks

- [x] Threshold rules with warning and critical levels and a duration; most specific scope wins (FR-ALR-001)
- [x] Alert lifecycle with who and when on every change (FR-ALR-002)
- [x] Dedup and rate limiting, with flapping grouped by a flap window (FR-ALR-003)
- [x] Route by team and severity to the SMTP email channel (FR-ALR-004)
- [ ] Maintenance windows (FR-ALR-005)

## Out of scope

- Channels other than email in the MVP (ADR 0010)

## Tests

Tests name the requirement they cover, for example `test_fr_col_002_timeout_cancels_probe`, and carry `@pytest.mark.fr("<ID>")`. `specs/traceability.yaml` lists them.
