# Open questions

Questions that block or shape a requirement. Close one by recording the answer in the product
spec's Decisions table and, when it changes the design, in an ADR.

| # | Question | Affects | Status |
|---|---|---|---|
| 1 | Which teams own the PostgreSQL databases in the pilot? | Routing (FR-ALR-004), team scoping, pilot gate | Open |
| 2 | What data may be sent to Gemini, and with what redaction, before summaries are turned on? | FR-AGT-004, FR-AGT-005 | Open: needs an ADR before the feature is enabled |
| 3 | What fleet size should load tests target beyond today's 10 to 20 instances per engine? | NFR-002, NFR-005 | Open |

## Answered
- SQL Server target: SQL Server 2025 only, in Phase 2 (ADR 0011).
- Language model: Gemini only, off by default (ADR 0007).
