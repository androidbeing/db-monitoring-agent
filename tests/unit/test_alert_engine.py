"""Alert engine: FR-ALR-001 to FR-ALR-004, FR-ALR-006, FR-ALR-008, NFR-004 (spec: features/009)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from dbsentinel.agent.alerting import AlertEngine, AlertStateError
from dbsentinel.core.config import AlertingSettings, AlertRoute
from dbsentinel.domain.alerts import (
    AlertRuleCreate,
    AlertState,
    Operator,
    RuleScope,
    Severity,
)
from dbsentinel.domain.models import Engine, Environment, Instance, InstanceCreate, Sample
from dbsentinel.notify.channels import Notification
from dbsentinel.notify.router import AlertRouter
from dbsentinel.storage.alert_repo import AlertRepository, DuplicateRuleError
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import InMemoryMetricStore

T0 = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
ONCALL = "db-oncall@example.com"


class FakeChannel:
    name = "fake"

    def __init__(self) -> None:
        self.sent: list[Notification] = []
        self.fail = False

    async def send(self, notification: Notification) -> None:
        if self.fail:
            raise ConnectionRefusedError("smtp.example.internal:25 refused")
        self.sent.append(notification)


class Harness:
    def __init__(self, settings: AlertingSettings | None = None) -> None:
        self.settings = settings or AlertingSettings(
            routes=[AlertRoute(team="Monitoring", recipients=[ONCALL])]
        )
        self.instances = InstanceRepository()
        self.store = InMemoryMetricStore()
        self.repo = AlertRepository()
        self.repo.seed_builtin_rules()
        self.channel = FakeChannel()
        self.engine = AlertEngine(
            self.repo, self.instances, self.store, self.settings, self.channel
        )
        self.db = self.add_instance("orders-db-example")

    def add_instance(self, name: str, **tags: str) -> Instance:
        return self.instances.add(
            InstanceCreate(
                name=name,
                engine=Engine.POSTGRESQL,
                host="db.example.internal",
                port=5432,
                database="orders",
                environment=Environment.PROD,
                team="monitoring",
                tags=tags,
                credential_ref="env:ORDERS_DSN",
            )
        )

    async def tick(self, at: datetime, instance: Instance | None = None, **values: float) -> None:
        inst = instance or self.db
        await self.store.write_samples(
            [Sample(time=at, instance_id=inst.id, metric=m, value=v) for m, v in values.items()]
        )
        await self.engine.evaluate_all(now=at)

    def open_for(self, metric: str, instance: Instance | None = None) -> list[object]:
        inst = instance or self.db
        return [
            a for a in self.repo.open_alerts() if a.instance_id == inst.id and a.metric == metric
        ]


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)


# FR-ALR-001 rules


@pytest.mark.fr("FR-ALR-001")
async def test_fr_alr_001_fires_only_after_the_full_duration() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=85, up=1)
    await h.tick(T0 + minutes(4), connections_used_pct=88)
    assert h.open_for("connections_used_pct") == [], "warning held 4 of 5 minutes"
    await h.tick(T0 + minutes(5), connections_used_pct=86)
    [alert] = h.repo.open_alerts()
    assert alert.severity is Severity.WARNING and alert.threshold == 80
    assert alert.started_at == T0 + minutes(5)


@pytest.mark.fr("FR-ALR-001")
async def test_fr_alr_001_a_dip_restarts_the_duration() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=85)
    await h.tick(T0 + minutes(3), connections_used_pct=50)
    await h.tick(T0 + minutes(6), connections_used_pct=85)
    await h.tick(T0 + minutes(10), connections_used_pct=85)
    assert h.repo.open_alerts() == []
    await h.tick(T0 + minutes(11), connections_used_pct=85)
    assert len(h.repo.open_alerts()) == 1


@pytest.mark.fr("FR-ALR-001")
async def test_fr_alr_001_missing_value_changes_nothing() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=97)
    await h.tick(T0 + minutes(6), connections_used_pct=97)
    [alert] = h.repo.open_alerts()
    other = h.add_instance("billing-db-example")
    await h.tick(T0 + minutes(7), instance=other, up=1)
    assert alert.state is AlertState.FIRING, "no new value for orders-db: nothing resolves"


@pytest.mark.fr("FR-ALR-001")
async def test_fr_alr_001_most_specific_rule_wins() -> None:
    h = Harness()
    tier1 = h.add_instance("ledger-db-example", tier="1")
    h.repo.add_rule(
        AlertRuleCreate(
            name="tier 1 connections",
            metric="connections_used_pct",
            operator=Operator.GT,
            warn=60,
            crit=70,
            scope=RuleScope.TAG,
            target="tier=1",
        )
    )
    h.repo.add_rule(
        AlertRuleCreate(
            name="orders connections",
            metric="connections_used_pct",
            operator=Operator.GT,
            crit=99,
            scope=RuleScope.INSTANCE,
            target=str(h.db.id),
        )
    )
    assert h.repo.rules_for(tier1)["connections_used_pct"].name == "tier 1 connections"
    assert h.repo.rules_for(h.db)["connections_used_pct"].name == "orders connections"
    other = h.add_instance("crm-db-example")
    assert h.repo.rules_for(other)["connections_used_pct"].name == "connections used"
    await h.tick(T0, instance=tier1, connections_used_pct=75)
    [alert] = h.repo.open_alerts()
    assert alert.rule_name == "tier 1 connections" and alert.severity is Severity.CRITICAL


@pytest.mark.fr("FR-ALR-001")
def test_fr_alr_001_rule_validation() -> None:
    with pytest.raises(ValidationError, match="warning level must be at or below"):
        AlertRuleCreate(name="x", metric="m", operator=Operator.GT, warn=90, crit=80)
    with pytest.raises(ValidationError, match="warning level, a critical level or both"):
        AlertRuleCreate(name="x", metric="m", operator=Operator.LT)
    with pytest.raises(ValidationError, match="key=value"):
        AlertRuleCreate(name="x", metric="m", operator=Operator.GT, crit=1, scope=RuleScope.TAG)
    with pytest.raises(ValidationError, match="instance id"):
        AlertRuleCreate(
            name="x", metric="m", operator=Operator.GT, crit=1, scope="instance", target="abc"
        )
    ok = AlertRuleCreate(name="x", metric="m", operator=Operator.LT, warn=20, crit=10)
    assert ok.warn == 20


@pytest.mark.fr("FR-ALR-001")
def test_fr_alr_001_duplicate_scope_and_metric_is_refused() -> None:
    repo = AlertRepository()
    repo.seed_builtin_rules()
    repo.seed_builtin_rules()
    assert len(repo.list_rules()) == 4, "seeding twice adds nothing"
    with pytest.raises(DuplicateRuleError):
        repo.add_rule(
            AlertRuleCreate(name="mine", metric="connections_used_pct", operator=">", crit=90)
        )


# FR-ALR-002 lifecycle


@pytest.mark.fr("FR-ALR-002")
async def test_fr_alr_002_escalate_downgrade_and_resolve_are_recorded() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=85)
    await h.tick(T0 + minutes(5), connections_used_pct=96)
    [alert] = h.repo.open_alerts()
    assert alert.severity is Severity.WARNING, "critical not yet held for 5 minutes"
    await h.tick(T0 + minutes(10), connections_used_pct=97)
    assert alert.severity is Severity.CRITICAL and alert.threshold == 95
    await h.tick(T0 + minutes(11), connections_used_pct=85)
    assert alert.severity is Severity.WARNING
    await h.tick(T0 + minutes(12), connections_used_pct=40)
    assert alert.state is AlertState.RESOLVED
    assert alert.resolved_at == T0 + minutes(12)
    assert alert.duration_s == 7 * 60
    actions = [e.action for e in h.repo.history(alert.id)]
    assert actions[:2] == ["opened", "notified"]
    assert "escalated" in actions and "downgraded" in actions and actions[-1] == "resolved"
    assert all(e.actor == "system" for e in h.repo.history(alert.id))


@pytest.mark.fr("FR-ALR-002")
async def test_fr_alr_002_ack_and_silence_record_who_and_when() -> None:
    h = Harness()
    await h.tick(T0, up=0)
    [alert] = h.repo.open_alerts()
    h.engine.acknowledge(alert.id, "operator@example.com", "looking", now=T0 + minutes(1))
    assert alert.state is AlertState.ACKNOWLEDGED and alert.acked_by == "operator@example.com"
    with pytest.raises(AlertStateError):
        h.engine.acknowledge(alert.id, "operator@example.com")
    h.engine.silence(alert.id, "operator@example.com", T0 + minutes(61), now=T0 + minutes(1))
    assert alert.state is AlertState.SILENCED
    last = h.repo.history(alert.id)[-1]
    assert (last.actor, last.action, last.time) == (
        "operator@example.com",
        "silenced",
        T0 + minutes(1),
    )
    with pytest.raises(ValueError, match="future"):
        h.engine.silence(alert.id, "o@example.com", T0, now=T0 + minutes(2))
    with pytest.raises(ValueError, match="7 days"):
        h.engine.silence(alert.id, "o@example.com", T0 + timedelta(days=8), now=T0)


@pytest.mark.fr("FR-ALR-002")
async def test_fr_alr_002_silence_ends_and_alert_fires_again() -> None:
    h = Harness()
    await h.tick(T0, up=0)
    [alert] = h.repo.open_alerts()
    h.engine.silence(alert.id, "operator@example.com", T0 + minutes(30), now=T0)
    sent = len(h.channel.sent)
    await h.tick(T0 + minutes(20), up=0)
    assert alert.state is AlertState.SILENCED and len(h.channel.sent) == sent
    await h.tick(T0 + minutes(31), up=0)
    assert alert.state is AlertState.FIRING
    assert h.channel.sent[-1].subject.endswith("is 0 (critical below 1)")
    assert "still firing after its silence ended" in h.channel.sent[-1].body


@pytest.mark.fr("FR-ALR-002")
async def test_fr_alr_002_resolved_alert_cannot_be_acknowledged() -> None:
    h = Harness()
    await h.tick(T0, up=0)
    [alert] = h.repo.open_alerts()
    await h.tick(T0 + minutes(1), up=1)
    with pytest.raises(AlertStateError, match="resolved"):
        h.engine.acknowledge(alert.id, "operator@example.com")
    with pytest.raises(LookupError):
        h.engine.acknowledge(uuid4(), "operator@example.com")


# FR-ALR-003 dedup and flapping


@pytest.mark.fr("FR-ALR-003")
async def test_fr_alr_003_one_email_while_firing_and_one_on_escalation() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=85)
    for m in range(5, 60, 1):
        await h.tick(T0 + minutes(m), connections_used_pct=85)
    assert [n.severity for n in h.channel.sent] == ["warning"]
    [alert] = h.repo.open_alerts()
    h.engine.acknowledge(alert.id, "operator@example.com", now=T0 + minutes(60))
    await h.tick(T0 + minutes(60), connections_used_pct=99)
    await h.tick(T0 + minutes(65), connections_used_pct=99)
    assert [n.severity for n in h.channel.sent] == ["warning", "critical"], (
        "an escalation notifies even when acknowledged"
    )


@pytest.mark.fr("FR-ALR-003")
async def test_fr_alr_003_flapping_reopens_and_stays_quiet() -> None:
    h = Harness()
    await h.tick(T0, up=0)
    [alert] = h.repo.open_alerts()
    for m in range(1, 10, 2):  # down, up, down, up ... every minute
        await h.tick(T0 + minutes(m), up=1)
        await h.tick(T0 + minutes(m + 1), up=0)
    assert h.repo.open_alerts() == [alert], "the same alert reopens"
    assert alert.flap_count == 5
    assert len(h.channel.sent) == 1, "no resolve or re-fire emails while flapping"
    await h.tick(T0 + minutes(11), up=1)
    await h.tick(T0 + minutes(20), up=1)
    assert len(h.channel.sent) == 1, "recovery email waits for the flap window"
    await h.tick(T0 + minutes(26), up=1)
    assert [n.severity for n in h.channel.sent] == ["critical", "resolved"]
    assert h.channel.sent[-1].subject == "orders-db-example: instance down resolved"
    assert alert.duration_s == 11 * 60
    await h.tick(T0 + minutes(40), up=1)
    assert len(h.channel.sent) == 2, "recovery is sent once"


@pytest.mark.fr("FR-ALR-003")
async def test_fr_alr_003_new_firing_after_flap_window_is_a_new_alert() -> None:
    h = Harness()
    await h.tick(T0, up=0)
    await h.tick(T0 + minutes(1), up=1)
    await h.tick(T0 + minutes(17), up=1)
    await h.tick(T0 + minutes(30), up=0)
    alerts = h.repo.list_alerts()
    assert len(alerts) == 2 and alerts[0].state is AlertState.FIRING
    assert [n.severity for n in h.channel.sent] == ["critical", "resolved", "critical"]


# FR-ALR-004 routing and email


@pytest.mark.fr("FR-ALR-004")
def test_fr_alr_004_routes_by_team_and_severity() -> None:
    router = AlertRouter(
        AlertingSettings(
            routes=[
                AlertRoute(team="monitoring", recipients=[ONCALL]),
                AlertRoute(
                    team="MONITORING", recipients=["dba-lead@example.com"], severities=["critical"]
                ),
            ],
            default_recipients=["platform@example.com"],
        )
    )
    assert router.recipients("Monitoring", "warning") == (ONCALL,)
    assert router.recipients("monitoring", "critical") == (ONCALL, "dba-lead@example.com")
    assert router.recipients("payments", "critical") == ("platform@example.com",)
    with pytest.raises(ValidationError, match="not an email address"):
        AlertRoute(team="x", recipients=["not-an-address"])


@pytest.mark.fr("FR-ALR-004")
async def test_fr_alr_004_email_content_and_no_route() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=97.24)
    await h.tick(T0 + minutes(5), connections_used_pct=97.24)
    [n] = h.channel.sent
    assert n.recipients == (ONCALL,)
    assert n.subject == "orders-db-example: connections used is 97.2 (critical above 95)"
    assert "Team: monitoring" in n.body and "critical above 95 for 5 min" in n.body
    assert "db.example.internal" not in n.body, "no hostnames in email"

    lonely = Harness(AlertingSettings())
    await lonely.tick(T0, up=0)
    [alert] = lonely.repo.open_alerts()
    assert lonely.channel.sent == [] and alert.notify_error == "no recipients for team 'monitoring'"
    assert lonely.repo.history(alert.id)[-1].action == "not sent"


@pytest.mark.fr("FR-ALR-004")
async def test_fr_alr_004_failed_send_is_retried_without_smtp_details() -> None:
    h = Harness()
    h.channel.fail = True
    await h.tick(T0, up=0)
    [alert] = h.repo.open_alerts()
    assert alert.notify_error == "send failed: ConnectionRefusedError"
    assert "example.internal" not in (alert.notify_error or "")
    h.channel.fail = False
    await h.tick(T0 + minutes(1), up=0)
    assert len(h.channel.sent) == 1 and alert.notify_error is None and alert.notified_firing


# FR-ALR-006 availability


@pytest.mark.fr("FR-ALR-006")
async def test_fr_alr_006_down_instance_alerts_at_once_and_skips_stale_rules() -> None:
    h = Harness()
    await h.tick(T0, connections_used_pct=50, up=1)
    await h.store.write_samples(
        [
            Sample(time=T0 + minutes(1), instance_id=h.db.id, metric="up", value=0),
            Sample(
                time=T0 + minutes(1), instance_id=h.db.id, metric="connections_used_pct", value=99
            ),
        ]
    )
    await h.engine.evaluate_instance(h.db, now=T0 + minutes(1))
    [alert] = h.repo.open_alerts()
    assert alert.rule_name == "instance down" and alert.severity is Severity.CRITICAL
    assert h.channel.sent[0].subject == "orders-db-example: instance down is 0 (critical below 1)"
    for m in range(2, 20):
        await h.tick(T0 + minutes(m), up=0)
    assert h.open_for("connections_used_pct") == [], "stale values while down are ignored"
    await h.tick(T0 + minutes(21), up=1, connections_used_pct=40)
    assert h.repo.open_alerts() == []


@pytest.mark.fr("FR-ALR-006")
def test_fr_alr_006_instance_down_rule_is_built_in() -> None:
    repo = AlertRepository()
    repo.seed_builtin_rules()
    rule = next(r for r in repo.list_rules() if r.metric == "up")
    assert (rule.name, rule.operator, rule.crit, rule.for_s, rule.builtin) == (
        "instance down",
        Operator.LT,
        1,
        0,
        True,
    )


# FR-ALR-008 evaluation loop


@pytest.mark.fr("FR-ALR-008")
async def test_fr_alr_008_disabled_rule_or_instance_resolves_its_alerts() -> None:
    h = Harness()
    await h.tick(T0, replica_lag_s=400)
    await h.tick(T0 + minutes(2), replica_lag_s=400)
    [alert] = h.repo.open_alerts()
    rule = h.repo.get_rule(alert.rule_id)
    assert rule is not None
    rule.enabled = False
    await h.tick(T0 + minutes(3), replica_lag_s=400)
    assert alert.state is AlertState.RESOLVED
    assert h.repo.history(alert.id)[-1].note == "rule disabled or removed"

    await h.tick(T0 + minutes(4), up=0)
    [down] = h.repo.open_alerts()
    h.instances.disable(h.db.id)
    await h.engine.evaluate_all(now=T0 + minutes(5))
    assert down.state is AlertState.RESOLVED
    assert h.repo.history(down.id)[-1].note == "instance disabled or removed"


@pytest.mark.fr("FR-ALR-008")
async def test_fr_alr_008_more_specific_rule_replaces_open_alert() -> None:
    h = Harness()
    await h.tick(T0, up=1, connections_used_pct=97)
    await h.tick(T0 + minutes(5), connections_used_pct=97)
    [alert] = h.repo.open_alerts()
    h.repo.add_rule(
        AlertRuleCreate(
            name="orders connections",
            metric="connections_used_pct",
            operator=Operator.GT,
            crit=99,
            scope=RuleScope.INSTANCE,
            target=str(h.db.id),
        )
    )
    await h.tick(T0 + minutes(6), connections_used_pct=97)
    assert alert.state is AlertState.RESOLVED
    assert h.repo.history(alert.id)[-1].note == "a more specific rule now applies"
    assert h.repo.open_alerts() == []


@pytest.mark.fr("FR-ALR-008")
async def test_fr_alr_008_one_failing_instance_does_not_stop_the_others() -> None:
    h = Harness()
    other = h.add_instance("billing-db-example")
    original = h.store.latest

    async def flaky(instance_id: object) -> dict[str, float]:
        if instance_id == h.db.id:
            raise RuntimeError("store hiccup")
        return await original(instance_id)  # type: ignore[arg-type]

    h.store.latest = flaky  # type: ignore[method-assign]
    await h.tick(T0, instance=other, up=0)
    assert [a.instance_name for a in h.repo.open_alerts()] == ["billing-db-example"]


@pytest.mark.fr("NFR-004")
async def test_nfr_004_breach_notifies_within_one_interval_of_its_duration() -> None:
    h = Harness()
    interval = timedelta(seconds=h.settings.evaluation_interval_s)
    breach_start = T0 + timedelta(seconds=17)  # between two ticks
    t = T0
    while not h.channel.sent:
        value = 97.0 if t >= breach_start else 10.0
        await h.tick(t, connections_used_pct=value)
        t += interval
    notified_at = t - interval
    duration_end = breach_start + timedelta(seconds=300)
    assert notified_at - duration_end <= timedelta(minutes=2)
