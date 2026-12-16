"""Process-wide services held on app.state. Swapped for store-backed versions later."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from dbsentinel.core.config import Settings
from dbsentinel.domain.models import Role, utcnow
from dbsentinel.plugins.registry import PluginRegistry
from dbsentinel.storage.alert_repo import AlertRepository
from dbsentinel.storage.instance_repo import InstanceRepository
from dbsentinel.storage.metric_store import InMemoryMetricStore, MetricStore

if TYPE_CHECKING:
    from dbsentinel.agent.alerting import AlertEngine


@dataclass
class User:
    email: str
    password_hash: str
    role: Role
    teams: tuple[str, ...] = ()


@dataclass
class AppState:
    settings: Settings
    instances: InstanceRepository = field(default_factory=InstanceRepository)
    metrics: MetricStore = field(default_factory=InMemoryMetricStore)
    plugins: PluginRegistry = field(default_factory=PluginRegistry)
    alerts: AlertRepository = field(default_factory=AlertRepository)
    alert_engine: AlertEngine | None = None
    users: dict[str, User] = field(default_factory=dict)
    collector_last_run: dict[str, datetime] = field(default_factory=dict)
    started_at: datetime = field(default_factory=utcnow)
