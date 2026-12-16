# 0010. Email over SMTP as the only MVP alert channel

Date: 2026-12-16 · Status: accepted

## Context
FR-ALR-004 asks for pluggable channels. The MVP needs one.

## Decision
Email over SMTP is the only channel in the MVP, routed by team and severity, behind the `Channel`
interface. Other channels are added later as `dbsentinel.channels` plugins. Local development uses
Mailpit from docker-compose.

## Consequences
SMTP credentials are secrets (ADR 0008). Dedup and rate limits (FR-ALR-003) apply before sending.
