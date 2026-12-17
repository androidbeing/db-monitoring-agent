# Alert engine with email

Status: draft · Phase: Phase 1 (pilot) · Source: [product spec](../000-product-spec.md#alerting),
[alerting](004-alerting.md), [ADR 0010](../../docs/adr/0010-email-over-smtp-as-the-mvp-channel.md),
[ADR 0013](../../docs/adr/0013-alert-evaluation-and-flapping.md)

## User story

As the Monitoring team, which owns the PostgreSQL 18 pilot databases, I get one email when a pilot
database goes down or passes a threshold for long enough, one more if it gets worse, and one when
it recovers. I can acknowledge or silence an alert through the API, and every change records who
made it and when.

## Scope

This spec refines FR-ALR-001 to FR-ALR-004 and adds FR-ALR-006 to FR-ALR-008. It closes the
"availability alert" task left open by [the PostgreSQL collector](008-postgresql-collector.md).
Maintenance windows (FR-ALR-005), incidents (FR-AGT-003) and the dashboard's alert pages (FR-UI-003)
come later and build on what is here.

## Requirements

| ID | Requirement | Acceptance criteria | Priority |
|---|---|---|---|
| FR-ALR-001 | Threshold rules with warning and critical levels and a duration | A rule has a metric, an operator (`>`, `>=`, `<`, `<=`), a warning level, a critical level (at least one), a duration `for_s` and a scope: `global`, `tag` (`key=value`) or `instance` (an instance id). It fires at a level only when the latest value has breached that level on every evaluation for at least `for_s`; a missing value changes nothing. For each instance and metric only the most specific enabled rule applies: instance, then tag, then global; among several matching tag rules the oldest wins. A second rule with the same scope, target and metric is refused with 409. Levels must be in order for the operator (for `>`, warning ≤ critical) or the rule is refused with 422 | M |
| FR-ALR-002 | Alert lifecycle | An alert is `firing`, `acknowledged`, `silenced` or `resolved`. Each change is stored as an event with the time, the actor (a user's email, or `system`) and a note. Acknowledging works from firing or silenced; silencing needs an end time in the future and at most 7 days away; neither works on a resolved alert (409). A silence that ends puts the alert back to firing. A resolved alert records `resolved_at` and its duration from the first time it fired. Severity moves up when the critical level is held for `for_s` and down when only the warning level is breached; both are events | M |
| FR-ALR-003 | Deduplicate and rate limit notifications | One alert per instance and rule at a time (its `dedup_key`). An alert notifies when it opens and when it escalates to critical; nothing else is resent while it fires, and acknowledged alerts are not reminded. Apart from an escalation, the same `dedup_key` sends at most one email per 15 minutes. If it fires again within 15 minutes of resolving (the flap window), the same alert reopens, its flap count goes up and the resolved email is never sent; the recovery email goes out once the alert has stayed resolved for the flap window | M |
| FR-ALR-004 | Route notifications to email by team and severity | Routes in config map a team name (case does not matter) and severities to email recipients; an alert goes to every route that matches its instance's team and severity, or to the default recipients when none match. With no recipients the alert is stored, nothing is sent, and the alert records why. A failed send is logged without SMTP details and retried on the next evaluation. Email over SMTP is the only channel (ADR 0010); for the pilot, the Monitoring team's route receives every alert for its databases | M |
| FR-ALR-006 | Availability alert | A built-in global rule `instance down` (`up` < 1, critical, `for_s` 0) is always present. When the collector marks an instance down after 3 failed health probes (FR-COL-003), that instance is evaluated at once, so the critical alert opens in the same cycle rather than at the next evaluation. It resolves when a health probe succeeds again. While an instance is down, its other rules are not evaluated and their alerts keep their state, because their latest values are stale | M |
| FR-ALR-007 | Alert and rule API | `GET /alert-rules` (viewer), `POST /alert-rules` and `PATCH /alert-rules/{id}` (operator); `GET /alerts` with filters `state`, `severity` and `instance_id`, newest first, and `GET /alerts/{id}` with its event history (viewer); `POST /alerts/{id}/ack` and `POST /alerts/{id}/silence` (operator). Built-in rules can be changed or disabled but not deleted. Errors are RFC 9457 problem details | M |
| FR-ALR-008 | Evaluation loop | Every enabled instance is evaluated every 60 s by default (`alerting.evaluation_interval_s`); one instance that fails to evaluate is logged and does not stop the others. Disabling a rule or an instance, or adding a more specific rule, resolves the alerts that no longer apply, with a note saying why. A breach notifies within one evaluation interval of its duration ending (NFR-004) | M |

Priority: M = must for MVP, S = should, C = could.

## Built-in rules

Seeded at startup when `alerting.default_rules` is true (the default). They mirror the status rules
in `domain/status.py`, so a red status and a critical alert agree. Operators tune them with
`PATCH /alert-rules/{id}` or override them with tag or instance rules.

| Name | Metric | Operator | Warning | Critical | For |
|---|---|---|---|---|---|
| instance down | `up` | `<` | none | 1 | 0 s |
| connections used | `connections_used_pct` | `>` | 80 | 95 | 5 min |
| replica lag | `replica_lag_s` | `>` | 60 | 300 | 2 min |
| storage used | `storage_used_pct` | `>` | 80 | 90 | 15 min |

`instance down` cannot be disabled: the pilot gate needs every outage to reach the Monitoring team.

## Email

Subject: `[CRITICAL] orders-db-example: connections used is 97.2 (critical above 95)`, with
`[WARNING]`, `[CRITICAL]` or `[RESOLVED]`. The body is plain text: instance name, environment, team,
metric, latest value, the level and duration that fired, when it started, the alert id, and for a
recovery the duration. No hostnames, credentials or query text are included.

## Configuration

```bash
DBSENTINEL_ALERTING__EVALUATION_INTERVAL_S=60
DBSENTINEL_ALERTING__DEDUP_WINDOW_S=900
DBSENTINEL_ALERTING__FLAP_WINDOW_S=900
# Pilot: every alert for the Monitoring team's databases goes to its on-call list
DBSENTINEL_ALERTING__ROUTES='[{"team": "monitoring", "recipients": ["db-oncall@example.com"]}]'
DBSENTINEL_ALERTING__DEFAULT_RECIPIENTS='[]'
```

A route may list `severities` (default: warning and critical).

## Tasks

- [x] Spec, and ADR 0013 for evaluation state and flapping
- [x] Rule, alert and event models; rule validation and scope matching (FR-ALR-001)
- [x] In-memory alert repository behind the same pattern as the instance registry
- [x] Alert engine: durations, escalation, resolve, flapping, silence expiry (FR-ALR-002, 003, 008)
- [x] Routing by team and severity, email notifications with retry (FR-ALR-004)
- [x] Built-in rules and the immediate availability alert from the collector (FR-ALR-006)
- [x] Alert and rule endpoints, OpenAPI contract (FR-ALR-007)
- [ ] Move rules, alerts and events to the agent store, together with the instance registry
- [ ] Maintenance windows (FR-ALR-005) and the alert pages in the dashboard (FR-UI-003)

## Out of scope

- Channels other than email (ADR 0010)
- Anomaly alerts (FR-AGT-001) and incidents (FR-AGT-003); the engine leaves room for a detector as
  the alert's source
- Cursor pagination on `GET /alerts` (capped at 500, newest first, until the store-backed version)
- Team scoping of who may acknowledge which alerts (roles only for now)
- Audit log entries for rule changes; alert changes are already recorded as events

## Tests

Tests name the requirement they cover and carry `@pytest.mark.fr("<ID>")`; see
`tests/unit/test_alert_engine.py` and `tests/unit/test_alert_api.py`.
