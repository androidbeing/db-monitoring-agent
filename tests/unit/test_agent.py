"""FR-AGT-001, FR-AGT-004."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from dbsentinel.agent.anomaly import MadBaselineDetector
from dbsentinel.agent.llm import GeminiTextModel, SummaryContext, build_text_model, strip_literals
from dbsentinel.core.config import LlmSettings

START = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)  # a Monday


def history(days: int) -> list[tuple[datetime, float]]:
    return [(START + timedelta(minutes=m), 100.0 + (m % 5)) for m in range(0, days * 1440, 10)]


@pytest.mark.fr("FR-AGT-001")
def test_fr_agt_001_needs_seven_days_before_it_fires() -> None:
    detector = MadBaselineDetector(history(3))
    spike = [(START + timedelta(days=7, minutes=i), 10_000.0) for i in range(3)]
    assert detector.ready is False
    assert detector.is_anomalous(spike) is False


@pytest.mark.fr("FR-AGT-001")
def test_fr_agt_001_flags_three_consecutive_outliers() -> None:
    detector = MadBaselineDetector(history(8))
    base = START + timedelta(days=14)
    assert detector.is_anomalous([(base + timedelta(minutes=i), 500.0) for i in range(3)])
    assert not detector.is_anomalous([(base + timedelta(minutes=i), 102.0) for i in range(3)])
    two_spikes = [(base, 102.0), (base + timedelta(minutes=1), 500.0), (base, 500.0)]
    assert not detector.is_anomalous(two_spikes)


@pytest.mark.fr("FR-AGT-004")
def test_fr_agt_004_disabled_means_no_model() -> None:
    assert build_text_model(LlmSettings(enabled=False), api_key=None) is None


@pytest.mark.fr("FR-AGT-004")
def test_fr_agt_004_enabled_uses_gemini_only() -> None:
    model = build_text_model(LlmSettings(enabled=True), api_key=SecretStr("placeholder"))
    assert isinstance(model, GeminiTextModel)
    with pytest.raises(ValueError, match="API key"):
        build_text_model(LlmSettings(enabled=True), api_key=None)


@pytest.mark.fr("FR-AGT-004")
def test_fr_agt_004_prompt_context_has_no_query_literals() -> None:
    assert strip_literals("SELECT * FROM t WHERE email = 'a@b.c' AND id = 42") == (
        "SELECT * FROM t WHERE email = ? AND id = ?"
    )
    prompt = SummaryContext(
        context_id="c1",
        instance_label="orders (prod)",
        metrics={"connections_used_pct": 91.0},
        query_fingerprints=["SELECT * FROM orders WHERE customer = 'Jane'"],
    ).to_prompt()
    assert "Jane" not in prompt and "connections_used_pct: 91.0" in prompt
