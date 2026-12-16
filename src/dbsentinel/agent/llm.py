"""Optional plain-language summaries (FR-AGT-004). Off by default.

Gemini is the only provider (ADR 0007). The model gets an aggregated, redacted context and
returns text only; it has no tools that write anywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import SecretStr

_QUOTED_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NUMBER_LITERAL = re.compile(r"\b\d+(?:\.\d+)?\b")


def strip_literals(sql: str) -> str:
    """Replace literals with ? so query text carries no customer data."""
    return _NUMBER_LITERAL.sub("?", _QUOTED_LITERAL.sub("?", sql))


@dataclass
class SummaryContext:
    """What the model may see: metric values and query fingerprints, no hostnames by default."""

    context_id: str
    instance_label: str
    metrics: dict[str, float]
    query_fingerprints: list[str] = field(default_factory=list)

    def to_prompt(self) -> str:
        lines = [f"Instance: {self.instance_label}", "Metrics:"]
        lines += [f"- {k}: {v}" for k, v in sorted(self.metrics.items())]
        if self.query_fingerprints:
            lines.append("Top query fingerprints:")
            lines += [f"- {strip_literals(q)}" for q in self.query_fingerprints]
        lines.append("Summarise what changed and cite each figure you use.")
        return "\n".join(lines)


@dataclass(frozen=True)
class Summary:
    text: str
    model: str
    context_id: str


class TextModel(Protocol):
    name: str

    async def summarise(self, ctx: SummaryContext) -> Summary: ...


class GeminiTextModel:
    """Gemini adapter stub. The API key comes from the secrets provider, never from code."""

    name = "gemini"

    def __init__(self, api_key: SecretStr, model: str) -> None:
        self._api_key = api_key
        self.model = model

    async def summarise(self, ctx: SummaryContext) -> Summary:
        # TODO(FR-AGT-004): call google-genai's async client with ctx.to_prompt(), once the
        # data-sharing ADR for hosted models is accepted (see specs/open-questions.md).
        raise NotImplementedError("Gemini summaries are not wired up yet")


def build_text_model(settings: Any, api_key: SecretStr | None) -> TextModel | None:
    """Return the configured model, or None when summaries are off (the system works without)."""
    if not settings.enabled:
        return None
    if api_key is None:
        raise ValueError("LLM is enabled but no Gemini API key was resolved")
    return GeminiTextModel(api_key=api_key, model=settings.model)
