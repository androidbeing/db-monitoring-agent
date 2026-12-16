"""NFR-009 (no secrets in logs), secrets providers and configurable retention."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from dbsentinel.core.config import Settings
from dbsentinel.core.logging import redact, redact_processor
from dbsentinel.core.secrets import (
    AwsSecretsManagerProvider,
    EnvSecretProvider,
    SecretNotFoundError,
    SecretResolver,
)
from dbsentinel.storage.metric_store import CounterRate


@pytest.mark.fr("NFR-009")
def test_nfr_009_redacts_dsn_and_key_values() -> None:
    line = (
        "connect postgresql://monitor:hunter2@db.example.internal:5432/x password=abc api_key: k1"
    )
    out = redact(line)
    assert "hunter2" not in out and "abc" not in out and "k1" not in out
    assert "postgresql://monitor:***@db.example.internal" in out


@pytest.mark.fr("NFR-009")
def test_nfr_009_processor_masks_sensitive_fields() -> None:
    event = redact_processor(None, "info", {"event": "x", "password": "p", "dsn": "d"})
    assert event["password"] == "***" and event["dsn"] == "***"


async def test_env_secret_provider_reads_named_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAMPLE_PG_DSN", "postgresql://u:p@localhost/db")
    resolver = SecretResolver(EnvSecretProvider(), AwsSecretsManagerProvider())
    secret = await resolver.resolve("env:SAMPLE_PG_DSN")
    assert secret.get_secret_value().startswith("postgresql://")
    assert "postgresql" not in repr(secret)
    with pytest.raises(SecretNotFoundError):
        await resolver.resolve("env:NOT_SET_ANYWHERE")
    with pytest.raises(NotImplementedError):
        await resolver.resolve("aws:dbsentinel/example")


def test_retention_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBSENTINEL_RETENTION__RAW_SAMPLES_DAYS", "7")
    monkeypatch.setenv("DBSENTINEL_RETENTION__STORE_QUERY_TEXT", "false")
    s = Settings(jwt_secret=SecretStr("test-secret-that-is-long-enough-for-hs256"), _env_file=None)  # type: ignore[call-arg]
    assert s.retention.raw_samples_days == 7
    assert s.retention.store_query_text is False
    assert s.retention.rollup_5m_days == 90 and s.retention.rollup_1h_days == 730


def test_counter_reset_gives_a_gap_not_a_negative_rate() -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    rate, iid, t = CounterRate(), uuid4(), datetime(2026, 1, 1, tzinfo=UTC)
    assert rate.rate(iid, "commits", t, 100) is None
    assert rate.rate(iid, "commits", t + timedelta(seconds=10), 150) == 5.0
    assert rate.rate(iid, "commits", t + timedelta(seconds=20), 3) is None
