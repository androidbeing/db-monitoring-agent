# 0011. Engines, versions and phasing

Date: 2026-12-16 · Status: accepted

## Context
The fleet today is PostgreSQL and SQL Server, 10 to 20 instances of each, on Amazon RDS in the
cloud, Amazon RDS on Outposts and plain on-premises servers. The agent runs both in AWS and
on-premises.

## Decision
- Phase 1 pilot: PostgreSQL 18, plugin `dbsentinel-postgresql` (asyncpg).
- Phase 2: SQL Server 2025 only (major version 17), plugin `dbsentinel-sqlserver` (aioodbc over
  the Microsoft ODBC driver).
- Other engines follow only when needed.
- One worker group per network zone, all writing to one agent store.

## Consequences
Plugins declare supported major versions; anything else is flagged on registration. The
500-instance targets in the NFRs are headroom over today's fleet.
