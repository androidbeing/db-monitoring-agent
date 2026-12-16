"""FR-ALR-003, FR-ALR-004."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dbsentinel.core.config import SmtpSettings
from dbsentinel.notify.channels import EmailChannel, Notification
from dbsentinel.notify.dedup import Deduplicator

T0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


@pytest.mark.fr("FR-ALR-003")
def test_fr_alr_003_same_key_notifies_once_per_15_minutes() -> None:
    dedup = Deduplicator()
    assert dedup.should_send("orders:conn", T0) is True
    assert dedup.should_send("orders:conn", T0 + timedelta(minutes=14)) is False
    assert dedup.should_send("other:conn", T0 + timedelta(minutes=1)) is True
    assert dedup.should_send("orders:conn", T0 + timedelta(minutes=15)) is True


@pytest.mark.fr("FR-ALR-003")
def test_fr_alr_003_resolve_resets_the_window() -> None:
    dedup = Deduplicator()
    dedup.should_send("k", T0)
    dedup.resolve("k")
    assert dedup.should_send("k", T0 + timedelta(minutes=1)) is True


@pytest.mark.fr("FR-ALR-004")
def test_fr_alr_004_email_message_is_built_for_smtp() -> None:
    channel = EmailChannel(SmtpSettings(sender="alerts@example.com"))
    msg = channel.build_message(
        Notification(
            dedup_key="k",
            severity="critical",
            subject="orders-db-example is down",
            body="3 failed health probes",
            recipients=("oncall@example.com", "dba@example.com"),
        )
    )
    assert msg["Subject"] == "[CRITICAL] orders-db-example is down"
    assert msg["To"] == "oncall@example.com, dba@example.com"
    assert msg["From"] == "alerts@example.com"
