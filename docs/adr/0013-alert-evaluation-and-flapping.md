# 0013. Alert evaluation state and flapping

Date: 2026-12-16 · Status: proposed

## Context
FR-ALR-001 needs a condition held for a duration, FR-ALR-003 asks for one email per real problem
and grouping of flapping alerts, and NFR-004 asks for a notification within 2 minutes of the
duration ending. The instance registry and users are still in memory; the agent store holds only
samples and snapshots.

## Options
1. Evaluate on every sample write in the collector. Fast, but ties alerting to collection and runs
   rules many times per cycle.
2. A separate evaluation loop that reads `MetricStore.latest()` per instance every 60 s and keeps,
   per instance and rule, the time each level was first breached.
3. Push rules into SQL over the sample table. Needs the store for every test and is hard to extend
   to anomaly detectors.

## Decision
Option 2. The evaluator keeps "breached since" times in memory. A missing value changes nothing.
The availability rule is also evaluated straight after the collector marks an instance down, so an
outage does not wait for the next tick.

Flapping is handled with a flap window (default 15 minutes): a resolved alert that fires again
within the window reopens instead of creating a new one, and its recovery email is held until it
has stayed resolved for the whole window. Apart from an escalation to critical, a `dedup_key`
sends at most one email per dedup window (15 minutes).

Rules, alerts and events live in an in-memory repository for now, like the instance registry, and
move to the agent store with it.

## Consequences
- A restart loses open alerts and breach times; an ongoing problem re-fires after its duration and
  may send one more email. Acceptable for the pilot; fixed when the repository moves to the store.
- Recovery emails arrive up to 15 minutes after the recovery, in exchange for no mail storms.
- One process evaluates all instances; with several workers this needs the same leases as
  collection (ADR 0004).
