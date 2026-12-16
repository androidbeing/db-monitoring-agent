"""Settings, loaded from environment variables (prefix DBSENTINEL_).

Retention periods and query-text storage are options, per the "Retention and compliance"
decision (docs/adr/0009-configurable-retention.md). The values below are the spec's defaults.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RetentionSettings(BaseModel):
    """How long each kind of data is kept. Spec: Data model > Retention defaults."""

    raw_samples_days: int = Field(default=14, ge=1)
    rollup_5m_days: int = Field(default=90, ge=1)
    rollup_1h_days: int = Field(default=730, ge=1)
    snapshots_days: int = Field(default=30, ge=1)
    events_days: int = Field(
        default=730, ge=1, description="Alerts, incidents, recommendations, audit"
    )
    store_query_text: bool = Field(
        True, description="Keep normalised query text; when false, keep only the fingerprint"
    )


class CollectionDefaults(BaseModel):
    """Default intervals per metric group (FR-COL-001) and probe timeout (FR-COL-002)."""

    health_interval_s: int = 30
    performance_interval_s: int = 60
    capacity_interval_s: int = 900
    inventory_interval_s: int = 21600
    probe_timeout_s: float = 5.0
    connect_timeout_s: float = 10.0
    down_after_failures: int = 3
    max_connections_per_instance: int = 1
    slow_query_threshold_ms: float = Field(default=1000.0, gt=0, description="FR-COL-010")
    sync_interval_s: int = Field(
        default=30, ge=5, description="How often new or disabled instances are picked up"
    )


class SmtpSettings(BaseModel):
    host: str = "localhost"
    port: int = 1025
    username: str | None = None
    password: SecretStr | None = None
    sender: str = "dbsentinel@example.com"
    starttls: bool = False


class AlertRoute(BaseModel):
    """Who gets email for a team's alerts, by severity (FR-ALR-004)."""

    team: str = Field(min_length=1)
    recipients: list[str] = Field(min_length=1)
    severities: list[Literal["warning", "critical"]] = ["warning", "critical"]

    @field_validator("recipients")
    @classmethod
    def _looks_like_email(cls, value: list[str]) -> list[str]:
        for address in value:
            local, at, domain = address.partition("@")
            if not (at and local and "." in domain) or " " in address:
                raise ValueError(f"not an email address: {address!r}")
        return value


class AlertingSettings(BaseModel):
    """Alert engine (spec: features/009, ADR 0013)."""

    evaluation_interval_s: int = Field(default=60, ge=5, description="FR-ALR-008")
    dedup_window_s: int = Field(default=900, ge=0, description="FR-ALR-003")
    flap_window_s: int = Field(default=900, ge=0, description="FR-ALR-003")
    default_rules: bool = Field(True, description="Seed the built-in rules (FR-ALR-006)")
    routes: list[AlertRoute] = Field(default_factory=list)
    default_recipients: list[str] = Field(
        default_factory=list, description="Used when no route matches the team and severity"
    )


class LlmSettings(BaseModel):
    """Optional Gemini summaries. Off by default; Gemini is the only provider (ADR 0007)."""

    enabled: bool = False
    provider: Literal["gemini"] = "gemini"
    model: str = "gemini-2.5-flash"
    api_key_ref: str = "env:GEMINI_API_KEY"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DBSENTINEL_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    environment: Literal["dev", "test", "staging", "prod"] = "dev"
    jwt_secret: SecretStr = Field(..., min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_ttl_s: int = 900
    jwt_refresh_ttl_s: int = 86400
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: SecretStr | None = None

    store_dsn: str = "postgresql://dbsentinel:dbsentinel@localhost:5432/dbsentinel"
    metric_store: Literal["memory", "postgres"] = Field(
        "memory", description="postgres writes to the agent store at store_dsn (FR-COL-006)"
    )
    collector_enabled: bool = Field(
        True, description="Run the scheduler and collectors in the API process (dev mode)"
    )
    secrets_provider: Literal["env", "aws"] = "env"
    aws_region: str | None = None

    cors_origins: list[str] = ["http://localhost:8501"]

    retention: RetentionSettings = RetentionSettings()
    collection: CollectionDefaults = CollectionDefaults()
    smtp: SmtpSettings = SmtpSettings()
    alerting: AlertingSettings = AlertingSettings()
    llm: LlmSettings = LlmSettings()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
