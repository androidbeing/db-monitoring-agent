# Open questions

Questions that block or shape a requirement. Close one by recording the answer in the product
spec's Decisions table and, when it changes the design, in an ADR.

| # | Question | Affects | Status |
|---|---|---|---|
| 1 | What data may be sent to Gemini, and with what redaction, before summaries are turned on? | FR-AGT-004, FR-AGT-005 | Open: needs an ADR before the feature is enabled |
| 2 | What fleet size should load tests target beyond today's 10 to 20 instances per engine? | NFR-002, NFR-005 | Open |

## Answered
- Pilot owners: the Monitoring team owns the PostgreSQL pilot databases, receives their alerts and signs off on connecting them (2026-12-16).
- SQL Server target: SQL Server 2025 only, in Phase 2 (ADR 0011).
- Language model: Gemini only, off by default (ADR 0007).
