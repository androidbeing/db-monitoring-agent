"""The alert engine: threshold rules, alert lifecycle and email notifications.

Spec: specs/features/009-alert-engine.md (FR-ALR-001 to FR-ALR-004, FR-ALR-006 to FR-ALR-008).
Design: docs/adr/0013-alert-evaluation-and-flapping.md.

Every evaluation reads the latest instance-level values from the metric store, applies the one
most specific rule per metric, and opens, escalates, downgrades or resolves alerts. "Breached
since" times live in memory, per alert key and level. Notifications go through the alert router
and one channel (email in the MVP), with dedup and a flap window.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from dbsentinel.core.config import AlertingSettings
from dbsentinel.domain.alerts import (
    SYSTEM_ACTOR,
    Alert,
    AlertRule,
    AlertState,
    Severity,
)
from dbsentinel.domain.models import Instance, utcnow
from dbsentinel.notify.channels import Channel, Notification
from dbsentinel.notify.dedup import within_window
from dbsentinel.notify.router import AlertRouter
from dbsentinel.storage.alert_repo import AVAILABILITY_METRIC, AlertRepository
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import MetricStore

log = structlog.get_logger(__name__)

MAX_SILENCE = timedelta(days=7)
_ANY = "any"
_CRITICAL = "critical"


class AlertStateError(ValueError):
    """The requested change does not fit the alert's current state (HTTP 409)."""


def alert_key(instance_id: UUID, rule_id: UUID) -> str:
    return f"{instance_id}:{rule_id}"


def _fmt(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1f}".rstrip("0").rstrip(".") if value % 1 else f"{value:.0f}"


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes, _ = divmod(seconds, 60)
    if minutes < 120:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


class AlertEngine:
    def __init__(
        self,
        repo: AlertRepository,
        instances: InstanceRepository,
        metrics: MetricStore,
        settings: AlertingSettings,
        channel: Channel | None,
    ) -> None:
        self.repo = repo
        self.instances = instances
        self.metrics = metrics
        self.settings = settings
        self.router = AlertRouter(settings)
        self.channel = channel
        self._since: dict[str, dict[str, datetime]] = {}
        self._awaiting_recovery: set[UUID] = set()
        self._lock = asyncio.Lock()

    @property
    def dedup_window(self) -> timedelta:
        return timedelta(seconds=self.settings.dedup_window_s)

    @property
    def flap_window(self) -> timedelta:
        return timedelta(seconds=self.settings.flap_window_s)

    # Evaluation (FR-ALR-008)

    async def evaluate_all(self, now: datetime | None = None) -> None:
        """One evaluation tick over every enabled instance."""
        now = now or utcnow()
        async with self._lock:
            enabled = {i.id: i for i in self.instances.list()}
            for instance in enabled.values():
                try:
                    await self._evaluate(instance, now)
                except Exception as exc:
                    log.error(
                        "alert_evaluation_failed", instance_id=str(instance.id), error=repr(exc)
                    )
            for alert in self.repo.open_alerts():
                if alert.instance_id not in enabled:
                    self._resolve(alert, now, "instance disabled or removed")
            self._end_silences(now)
            self._queue_recoveries(now)
            await self._flush(self.repo.open_alerts() + self._recovering(), now)

    async def evaluate_instance(self, instance: Instance, now: datetime | None = None) -> None:
        now = now or utcnow()
        async with self._lock:
            await self._evaluate(instance, now)
            await self._flush(
                [a for a in self.repo.open_alerts() if a.instance_id == instance.id], now
            )

    async def on_instance_down(self, instance: Instance) -> None:
        """Collector hook (FR-COL-003, FR-ALR-006): evaluate at once, so the availability alert
        opens in the same cycle. Never raises into the collector."""
        try:
            await self.evaluate_instance(instance)
        except Exception as exc:
            log.error("availability_alert_failed", instance_id=str(instance.id), error=repr(exc))

    async def _evaluate(self, instance: Instance, now: datetime) -> None:
        latest = await self.metrics.latest(instance.id)
        rules = self.repo.rules_for(instance)
        down = latest.get(AVAILABILITY_METRIC, 1.0) < 1.0
        applicable: set[str] = set()
        for metric, rule in rules.items():
            key = alert_key(instance.id, rule.id)
            applicable.add(key)
            if down and metric != AVAILABILITY_METRIC:
                continue  # stale values while the instance is down (FR-ALR-006)
            value = latest.get(metric)
            if value is None:
                continue  # a missing value changes nothing (FR-ALR-001)
            self._apply(instance, rule, key, value, now)
        for alert in self.repo.open_alerts():
            if alert.instance_id == instance.id and alert.dedup_key not in applicable:
                rule_now = self.repo.get_rule(alert.rule_id)
                why = (
                    "rule disabled or removed"
                    if rule_now is None or not rule_now.enabled
                    else "a more specific rule now applies"
                )
                self._resolve(alert, now, why)
        for key in [k for k in self._since if k.startswith(f"{instance.id}:")]:
            if key not in applicable:
                del self._since[key]

    def _apply(
        self, instance: Instance, rule: AlertRule, key: str, value: float, now: datetime
    ) -> None:
        level = rule.level(value)
        since = self._since.setdefault(key, {})
        if level is None:
            since.clear()
        else:
            since.setdefault(_ANY, now)
            if level is Severity.CRITICAL:
                since.setdefault(_CRITICAL, now)
            else:
                since.pop(_CRITICAL, None)

        def held(which: str) -> bool:
            return which in since and (now - since[which]).total_seconds() >= rule.for_s

        effective: Severity | None = None
        if level is Severity.CRITICAL and held(_CRITICAL):
            effective = Severity.CRITICAL
        elif level is not None and rule.warn is not None and held(_ANY):
            effective = Severity.WARNING

        alert = self.repo.open_alert(key)
        if alert is not None:
            alert.value = value
            if level is None:
                self._resolve(alert, now, "value back within limits")
                return
            if effective is not None and effective.rank > alert.severity.rank:
                self._change_severity(alert, rule, effective, now, "escalated")
                alert.pending_notification = "escalated"
            elif level is Severity.WARNING and alert.severity is Severity.CRITICAL:
                self._change_severity(alert, rule, Severity.WARNING, now, "downgraded")
            self.repo.save(alert)
            return

        if effective is None:
            return
        previous = self.repo.last_resolved(key)
        if (
            previous is not None
            and previous.resolved_at is not None
            and now - previous.resolved_at < self.flap_window
        ):
            self._reopen(previous, rule, effective, value, now)
            return
        alert = Alert(
            dedup_key=key,
            rule_id=rule.id,
            rule_name=rule.name,
            instance_id=instance.id,
            instance_name=instance.name,
            team=instance.team,
            metric=rule.metric,
            severity=effective,
            value=value,
            threshold=rule.threshold(effective),
            started_at=now,
            updated_at=now,
            pending_notification="firing",
        )
        self.repo.save(alert)
        self.repo.record(
            alert,
            time=now,
            actor=SYSTEM_ACTOR,
            action="opened",
            note=f"{rule.metric} is {_fmt(value)}, {self._condition(rule, effective)}",
        )

    def _condition(self, rule: AlertRule, severity: Severity) -> str:
        held = f" for {_duration(rule.for_s)}" if rule.for_s else ""
        return f"{severity.value} {rule.operator.words} {_fmt(rule.threshold(severity))}{held}"

    def _change_severity(
        self, alert: Alert, rule: AlertRule, severity: Severity, now: datetime, action: str
    ) -> None:
        alert.severity = severity
        alert.threshold = rule.threshold(severity)
        alert.updated_at = now
        self.repo.record(
            alert,
            time=now,
            actor=SYSTEM_ACTOR,
            action=action,
            note=f"{rule.metric} is {_fmt(alert.value)}, {self._condition(rule, severity)}",
        )

    def _reopen(
        self, alert: Alert, rule: AlertRule, severity: Severity, value: float, now: datetime
    ) -> None:
        """Flapping (FR-ALR-003): the same alert reopens; the recovery email is not sent."""
        self._awaiting_recovery.discard(alert.id)
        alert.state = AlertState.FIRING
        alert.resolved_at = None
        alert.acked_by = None
        alert.acked_at = None
        alert.silenced_until = None
        alert.flap_count += 1
        alert.severity = severity
        alert.threshold = rule.threshold(severity)
        alert.value = value
        alert.updated_at = now
        alert.pending_notification = "firing"
        self.repo.save(alert)
        self.repo.record(
            alert,
            time=now,
            actor=SYSTEM_ACTOR,
            action="reopened",
            note=f"fired again within the flap window ({alert.flap_count} times)",
        )

    def _resolve(self, alert: Alert, now: datetime, note: str) -> None:
        alert.state = AlertState.RESOLVED
        alert.resolved_at = now
        alert.silenced_until = None
        alert.updated_at = now
        alert.pending_notification = None
        self._since.pop(alert.dedup_key, None)
        self.repo.save(alert)
        self.repo.record(alert, time=now, actor=SYSTEM_ACTOR, action="resolved", note=note)
        if alert.notified_firing and not alert.notified_resolved:
            self._awaiting_recovery.add(alert.id)

    def _end_silences(self, now: datetime) -> None:
        for alert in self.repo.open_alerts():
            if alert.state is AlertState.SILENCED and (
                alert.silenced_until is None or alert.silenced_until <= now
            ):
                alert.state = AlertState.FIRING
                alert.silenced_until = None
                alert.updated_at = now
                alert.pending_notification = "unsilenced"
                self.repo.save(alert)
                self.repo.record(
                    alert, time=now, actor=SYSTEM_ACTOR, action="unsilenced", note="silence ended"
                )

    def _queue_recoveries(self, now: datetime) -> None:
        for aid in list(self._awaiting_recovery):
            alert = self.repo.get(aid)
            if alert is None or alert.state.is_open:
                self._awaiting_recovery.discard(aid)
                continue
            if alert.resolved_at is not None and now - alert.resolved_at >= self.flap_window:
                alert.pending_notification = "resolved"

    def _recovering(self) -> list[Alert]:
        return [
            a
            for aid in self._awaiting_recovery
            if (a := self.repo.get(aid)) is not None and a.pending_notification
        ]

    # Notifications (FR-ALR-003, FR-ALR-004)

    async def _flush(self, alerts: list[Alert], now: datetime) -> None:
        for alert in alerts:
            kind = alert.pending_notification
            if kind is None:
                continue
            if alert.state is AlertState.SILENCED and kind != "resolved":
                alert.pending_notification = None
                continue
            if kind != "escalated" and within_window(
                alert.last_notified_at, now, self.dedup_window
            ):
                if kind != "resolved":
                    alert.pending_notification = None  # rate limited; flapping stays quiet
                continue  # a recovery email waits for the window instead
            recipients = self.router.recipients(alert.team, alert.severity.value)
            if not recipients or self.channel is None:
                alert.pending_notification = None
                alert.notify_error = (
                    f"no recipients for team {alert.team!r}" if not recipients else "no channel"
                )
                self._finish_recovery(alert, kind)
                self.repo.record(
                    alert, time=now, actor=SYSTEM_ACTOR, action="not sent", note=alert.notify_error
                )
                log.warning("alert_unrouted", alert_id=str(alert.id), team=alert.team)
                continue
            try:
                await self.channel.send(self._notification(alert, kind, recipients, now))
            except Exception as exc:
                # SMTP errors can hold server details, so only the type is kept.
                alert.notify_error = f"send failed: {type(exc).__name__}"
                log.error("alert_send_failed", alert_id=str(alert.id), error=type(exc).__name__)
                continue  # retried on the next evaluation
            alert.pending_notification = None
            alert.notify_error = None
            alert.last_notified_at = now
            if kind == "resolved":
                alert.notified_resolved = True
            else:
                alert.notified_firing = True
            self._finish_recovery(alert, kind)
            self.repo.record(
                alert,
                time=now,
                actor=SYSTEM_ACTOR,
                action="notified",
                note=f"{kind} email to {len(recipients)} recipient(s)",
            )

    def _finish_recovery(self, alert: Alert, kind: str) -> None:
        if kind == "resolved":
            self._awaiting_recovery.discard(alert.id)

    def _notification(
        self, alert: Alert, kind: str, recipients: tuple[str, ...], now: datetime
    ) -> Notification:
        instance = self.instances.get(alert.instance_id)
        environment = instance.environment.value if instance else "unknown"
        rule = self.repo.get_rule(alert.rule_id)
        condition = self._condition(rule, alert.severity) if rule else alert.severity.value
        if kind == "resolved":
            severity = "resolved"
            subject = f"{alert.instance_name}: {alert.rule_name} resolved"
            took = _duration(alert.duration_s or 0)
            lead = f"{alert.rule_name} on {alert.instance_name} resolved after {took}."
        else:
            severity = alert.severity.value
            subject = f"{alert.instance_name}: {alert.rule_name} is {_fmt(alert.value)}"
            if rule is not None:
                subject += (
                    f" ({alert.severity.value} {rule.operator.words} {_fmt(alert.threshold)})"
                )
            leads = {
                "firing": "started",
                "escalated": "is now critical",
                "unsilenced": "is still firing after its silence ended",
            }
            lead = f"{alert.rule_name} on {alert.instance_name} {leads.get(kind, kind)}."
        lines = [
            lead,
            "",
            f"Instance: {alert.instance_name} ({environment})",
            f"Team: {alert.team}",
            f"Metric: {alert.metric} = {_fmt(alert.value)}",
            f"Condition: {condition}",
            f"Started: {alert.started_at.isoformat(timespec='seconds')}",
            f"State: {alert.state.value}",
            f"Alert id: {alert.id}",
        ]
        if alert.flap_count:
            lines.append(f"Fired again within the flap window: {alert.flap_count} times")
        return Notification(
            dedup_key=alert.dedup_key,
            severity=severity,
            subject=subject,
            body="\n".join(lines) + "\n",
            recipients=recipients,
        )

    # Lifecycle actions from the API (FR-ALR-002)

    def acknowledge(
        self, alert_id: UUID, actor: str, note: str = "", now: datetime | None = None
    ) -> Alert:
        now = now or utcnow()
        alert = self._get_open(alert_id)
        if alert.state is AlertState.ACKNOWLEDGED:
            raise AlertStateError("alert is already acknowledged")
        alert.state = AlertState.ACKNOWLEDGED
        alert.acked_by = actor
        alert.acked_at = now
        alert.silenced_until = None
        alert.updated_at = now
        self.repo.save(alert)
        self.repo.record(alert, time=now, actor=actor, action="acknowledged", note=note)
        return alert

    def silence(
        self,
        alert_id: UUID,
        actor: str,
        until: datetime,
        note: str = "",
        now: datetime | None = None,
    ) -> Alert:
        now = now or utcnow()
        if until <= now:
            raise ValueError("a silence must end in the future")
        if until - now > MAX_SILENCE:
            raise ValueError("a silence can last at most 7 days")
        alert = self._get_open(alert_id)
        alert.state = AlertState.SILENCED
        alert.silenced_until = until
        alert.updated_at = now
        self.repo.save(alert)
        self.repo.record(
            alert,
            time=now,
            actor=actor,
            action="silenced",
            note=f"until {until.isoformat(timespec='minutes')}" + (f": {note}" if note else ""),
        )
        return alert

    def _get_open(self, alert_id: UUID) -> Alert:
        alert = self.repo.get(alert_id)
        if alert is None:
            raise LookupError("alert not found")
        if not alert.state.is_open:
            raise AlertStateError("alert is resolved")
        return alert
