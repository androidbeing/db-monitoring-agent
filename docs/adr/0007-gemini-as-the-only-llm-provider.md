# 0007. Gemini as the only language model provider

Date: 2026-12-16 · Status: accepted

## Context
Plain-language summaries and ask-the-agent (FR-AGT-004, FR-AGT-005) are optional. The decision
was to use no small or local model and no AWS-hosted model.

## Decision
Google Gemini is the only provider, behind a `TextModel` adapter so the core has no hard
dependency on it. The feature is off by default (`DBSENTINEL_LLM__ENABLED=false`). The API key is a
secret like any other: an environment variable in dev, AWS Secrets Manager once deployed. The
model name is a config value.

The model gets an aggregated, redacted context (metric values, query fingerprints with literals
removed, no hostnames unless allowed) and returns text only. Every summary stores the context id
and model used.

## Consequences
Before the feature is turned on, a further ADR records exactly what data may be sent to a hosted
service and the redaction rules (see specs/open-questions.md).
