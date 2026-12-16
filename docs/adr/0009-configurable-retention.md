# 0009. Configurable retention

Date: 2026-12-16 · Status: accepted

## Context
Retention and compliance rules may differ by data type and environment.

## Decision
Retention periods and whether query text is kept are settings (`DBSENTINEL_RETENTION__*`), with
these defaults: raw samples 14 days, 5 minute rollups 90 days, 1 hour rollups 2 years, snapshots
30 days, alerts, incidents, recommendations and audit 2 years. Query text is stored normalised
with literals removed; `store_query_text=false` keeps only the fingerprint.

## Consequences
The store re-applies TimescaleDB retention policies from config at startup.
