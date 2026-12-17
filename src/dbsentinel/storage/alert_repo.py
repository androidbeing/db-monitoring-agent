"""Alert rules, alerts and events. In-memory for now; moves to the agent store together with the
instance registry (ADR 0013)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from dbsentinel.domain.alerts import (
    Alert,
    AlertEvent,
    AlertRule,
    AlertRuleCreate,
    AlertState,
    Operator,
    RuleScope,
    Severity,
)
from dbsentinel.domain.models import Instance, utcnow


class DuplicateRuleError(ValueError):
    """A rule with the same scope, target and metric already exists."""


BUILTIN_RULES: tuple[AlertRuleCreate, ...] = (
    AlertRuleCreate(name="instance down", metric="up", operator=Operator.LT, crit=1, for_s=0),
    AlertRuleCreate(
        name="connections used",
        metric="connections_used_pct",
        operator=Operator.GT,
        warn=80,
        crit=95,
        for_s=300,
    ),
    AlertRuleCreate(
        name="replica lag",
        metric="replica_lag_s",
        operator=Operator.GT,
        warn=60,
        crit=300,
        for_s=120,
    ),
    AlertRuleCreate(
        name="storage used",
        metric="storage_used_pct",
        operator=Operator.GT,
        warn=80,
        crit=90,
        for_s=900,
    ),
)
AVAILABILITY_METRIC = "up"


class AlertRepository:
    def __init__(self) -> None:
        self._rules: dict[UUID, AlertRule] = {}
        self._alerts: dict[UUID, Alert] = {}
        self._events: dict[UUID, list[AlertEvent]] = {}
        self._open: dict[str, UUID] = {}
        self._last_resolved: dict[str, UUID] = {}

    # Rules (FR-ALR-001)

    def seed_builtin_rules(self) -> None:
        for rule in BUILTIN_RULES:
            exists = any(
                r.builtin and r.metric == rule.metric and r.scope is RuleScope.GLOBAL
                for r in self._rules.values()
            )
            if not exists:
                self.add_rule(rule, builtin=True)

    def add_rule(self, data: AlertRuleCreate, *, builtin: bool = False) -> AlertRule:
        for r in self._rules.values():
            if (r.scope, r.target, r.metric) == (data.scope, data.target, data.metric):
                raise DuplicateRuleError(
                    f"rule {r.name!r} already covers {data.metric} for this scope"
                )
        rule = AlertRule(**data.model_dump(), builtin=builtin)
        self._rules[rule.id] = rule
        return rule

    def get_rule(self, rule_id: UUID) -> AlertRule | None:
        return self._rules.get(rule_id)

    def replace_rule(self, rule: AlertRule) -> AlertRule:
        rule.updated_at = utcnow()
        self._rules[rule.id] = rule
        return rule

    def list_rules(self) -> list[AlertRule]:
        return sorted(self._rules.values(), key=lambda r: (r.metric, r.scope.specificity, r.name))

    def rules_for(self, instance: Instance) -> dict[str, AlertRule]:
        """The one rule per metric that applies to an instance: most specific scope wins,
        then the oldest rule (FR-ALR-001)."""
        chosen: dict[str, AlertRule] = {}
        for rule in self._rules.values():
            if not rule.enabled or not rule.applies_to(instance):
                continue
            best = chosen.get(rule.metric)
            key = (-rule.scope.specificity, rule.created_at, str(rule.id))
            if best is None or key < (-best.scope.specificity, best.created_at, str(best.id)):
                chosen[rule.metric] = rule
        return chosen

    # Alerts (FR-ALR-002)

    def open_alert(self, dedup_key: str) -> Alert | None:
        aid = self._open.get(dedup_key)
        return self._alerts.get(aid) if aid else None

    def last_resolved(self, dedup_key: str) -> Alert | None:
        aid = self._last_resolved.get(dedup_key)
        return self._alerts.get(aid) if aid else None

    def open_alerts(self) -> list[Alert]:
        return [self._alerts[aid] for aid in self._open.values()]

    def all_alerts(self) -> Iterable[Alert]:
        return self._alerts.values()

    def get(self, alert_id: UUID) -> Alert | None:
        return self._alerts.get(alert_id)

    def save(self, alert: Alert) -> Alert:
        self._alerts[alert.id] = alert
        if alert.state.is_open:
            self._open[alert.dedup_key] = alert.id
            if self._last_resolved.get(alert.dedup_key) == alert.id:
                del self._last_resolved[alert.dedup_key]
        else:
            if self._open.get(alert.dedup_key) == alert.id:
                del self._open[alert.dedup_key]
            self._last_resolved[alert.dedup_key] = alert.id
        return alert

    def record(
        self, alert: Alert, *, time: datetime, actor: str, action: str, note: str = ""
    ) -> AlertEvent:
        event = AlertEvent(
            time=time,
            actor=actor,
            action=action,
            state=alert.state,
            severity=alert.severity,
            note=note,
        )
        self._events.setdefault(alert.id, []).append(event)
        return event

    def history(self, alert_id: UUID) -> list[AlertEvent]:
        return list(self._events.get(alert_id, []))

    def list_alerts(
        self,
        *,
        state: AlertState | None = None,
        severity: Severity | None = None,
        instance_id: UUID | None = None,
        limit: int = 500,
    ) -> list[Alert]:
        found = [
            a
            for a in self._alerts.values()
            if (state is None or a.state is state)
            and (severity is None or a.severity is severity)
            and (instance_id is None or a.instance_id == instance_id)
        ]
        found.sort(key=lambda a: a.updated_at, reverse=True)
        return found[:limit]
