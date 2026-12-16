# 0004. Scheduling with APScheduler and leases

Date: 2026-12-16 · Status: accepted

## Context
Each instance has metric groups on different intervals (FR-COL-001). Workers run in several
network zones (AWS and on-premises) and must not collect the same instance twice.

## Decision
APScheduler 3 runs collection jobs in-process, one job per instance and metric group, with
`max_instances=1` and coalescing so an overrunning cycle is skipped and logged. When several
workers run, a lease table in the agent store assigns each instance to one worker; workers are
tagged by network zone and only take instances they can reach.

## Alternatives considered
A task queue (Celery, Arq) with a broker: more moving parts than 20 to 40 instances need. A later
ADR can swap it in if load tests (NFR-002) call for it.

## Consequences
Dev mode needs no broker. The lease table is Phase 3 work.
