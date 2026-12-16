"""Alert rules, alerts and their history (FR-ALR-001, FR-ALR-002). Spec: features/009."""

from __future__ import annotations

import operator as op
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field, computed_field, model_validator

from dbsentinel.domain.models import Instance, utcnow


class RuleScope(StrEnum):
    GLOBAL = "global"
    TAG = "tag"
    INSTANCE = "instance"

    @property
    def specificity(self) -> int:
        return {RuleScope.GLOBAL: 0, RuleScope.TAG: 1, RuleScope.INSTANCE: 2}[self]


class Operator(StrEnum):
    GT = ">"
    GE = ">="
    LT = "<"
    LE = "<="

    @property
    def compare(self) -> Callable[[float, float], bool]:
        return {
            Operator.GT: op.gt,
            Operator.GE: op.ge,
            Operator.LT: op.lt,
            Operator.LE: op.le,
        }[self]

    @property
    def words(self) -> str:
        return {
            Operator.GT: "above",
            Operator.GE: "at or above",
            Operator.LT: "below",
            Operator.LE: "at or below",
        }[self]

    @property
    def above(self) -> bool:
        return self in (Operator.GT, Operator.GE)


class Severity(StrEnum):
    WARNING = "warning"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {Severity.WARNING: 1, Severity.CRITICAL: 2}[self]


class AlertState(StrEnum):
    FIRING = "firing"
    ACKNOWLEDGED = "acknowledged"
    SILENCED = "silenced"
    RESOLVED = "resolved"

    @property
    def is_open(self) -> bool:
        return self is not AlertState.RESOLVED


SYSTEM_ACTOR = "system"


class AlertRuleLevels(BaseModel):
    operator: Operator
    warn: float | None = None
    crit: float | None = None
    for_s: int = Field(default=0, ge=0, le=86400)

    @model_validator(mode="after")
    def _levels_in_order(self) -> Self:
        if self.warn is None and self.crit is None:
            raise ValueError("a rule needs a warning level, a critical level or both")
        if self.warn is not None and self.crit is not None:
            ok = self.warn <= self.crit if self.operator.above else self.warn >= self.crit
            if not ok:
                word = "at or below" if self.operator.above else "at or above"
                raise ValueError(f"the warning level must be {word} the critical level")
        return self


class AlertRuleCreate(AlertRuleLevels):
    """FR-ALR-001. target is "key=value" for a tag rule and an instance id for an instance rule."""

    name: str = Field(min_length=1, max_length=200)
    metric: str = Field(min_length=1, max_length=200, pattern=r"^[a-z0-9_.]+$")
    scope: RuleScope = RuleScope.GLOBAL
    target: str | None = Field(default=None, max_length=300)
    enabled: bool = True

    @model_validator(mode="after")
    def _target_fits_scope(self) -> Self:
        if self.scope is RuleScope.GLOBAL:
            if self.target:
                raise ValueError("a global rule takes no target")
        elif self.scope is RuleScope.TAG:
            key, sep, value = (self.target or "").partition("=")
            if not (sep and key and value):
                raise ValueError("a tag rule's target is key=value")
        else:
            try:
                UUID(self.target or "")
            except ValueError:
                raise ValueError("an instance rule's target is an instance id") from None
        return self


class AlertRulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    operator: Operator | None = None
    warn: float | None = None
    crit: float | None = None
    for_s: int | None = Field(default=None, ge=0, le=86400)
    enabled: bool | None = None


class AlertRule(AlertRuleCreate):
    id: UUID = Field(default_factory=uuid4)
    builtin: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def applies_to(self, instance: Instance) -> bool:
        if self.scope is RuleScope.GLOBAL:
            return True
        if self.scope is RuleScope.TAG:
            key, _, value = (self.target or "").partition("=")
            return instance.tags.get(key) == value
        return self.target == str(instance.id)

    def level(self, value: float) -> Severity | None:
        """The highest level the value breaches right now, if any."""
        cmp = self.operator.compare
        if self.crit is not None and cmp(value, self.crit):
            return Severity.CRITICAL
        if self.warn is not None and cmp(value, self.warn):
            return Severity.WARNING
        return None

    def threshold(self, severity: Severity) -> float | None:
        return self.crit if severity is Severity.CRITICAL else self.warn


class AlertEvent(BaseModel):
    """One change in an alert's life: who, when and what (FR-ALR-002)."""

    time: datetime
    actor: str
    action: str  # opened, escalated, downgraded, acknowledged, silenced, unsilenced, ...
    state: AlertState
    severity: Severity
    note: str = ""


class Alert(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    dedup_key: str
    rule_id: UUID
    rule_name: str
    instance_id: UUID
    instance_name: str
    team: str
    metric: str
    severity: Severity
    state: AlertState = AlertState.FIRING
    value: float
    threshold: float | None
    started_at: datetime
    updated_at: datetime
    acked_by: str | None = None
    acked_at: datetime | None = None
    silenced_until: datetime | None = None
    resolved_at: datetime | None = None
    flap_count: int = 0
    last_notified_at: datetime | None = None
    notified_firing: bool = False
    notified_resolved: bool = False
    pending_notification: str | None = Field(
        default=None, description="firing, escalated, unsilenced or resolved, until it is sent"
    )
    notify_error: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_s(self) -> float | None:
        if self.resolved_at is None:
            return None
        return round((self.resolved_at - self.started_at).total_seconds(), 1)


class AlertWithHistory(Alert):
    history: list[AlertEvent] = Field(default_factory=list)


class AckRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class SilenceRequest(BaseModel):
    until: AwareDatetime = Field(description="When the silence ends; at most 7 days from now")
    note: str = Field(default="", max_length=500)
