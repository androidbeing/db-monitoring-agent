"""FR-COL-001, FR-COL-002, FR-COL-003, NFR-008."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from dbsentinel.collectors.runner import run_probe, run_probes
from dbsentinel.collectors.scheduler import interval_for
from dbsentinel.core.config import CollectionDefaults
from dbsentinel.domain.models import MetricGroup, Sample, Snapshot
from dbsentinel.domain.status import AvailabilityTracker
from dbsentinel.plugins.protocols import ProbeContext


class FakeProbe:
    group = MetricGroup.HEALTH
    default_interval_s = 30

    def __init__(self, delay_s: float = 0.0, fail: bool = False) -> None:
        self.delay_s = delay_s
        self.fail = fail

    async def collect(self, conn: Any, ctx: ProbeContext) -> list[Sample | Snapshot]:
        await asyncio.sleep(self.delay_s)
        if self.fail:
            raise ConnectionError("unreachable")
        return [Sample(time=ctx.now, instance_id=ctx.instance_id, metric="up", value=1.0)]


def ctx() -> ProbeContext:
    return ProbeContext(instance_id=uuid4(), now=datetime.now(UTC), statement_timeout_s=5)


@pytest.mark.fr("FR-COL-001")
def test_fr_col_001_default_intervals_and_overrides() -> None:
    d = CollectionDefaults()
    assert interval_for(MetricGroup.HEALTH, d) == 30
    assert interval_for(MetricGroup.LOCKS, d) == 60
    assert interval_for(MetricGroup.CAPACITY, d) == 900
    assert interval_for(MetricGroup.MAINTENANCE, d) == 21600
    assert interval_for(MetricGroup.HEALTH, d, {"health_interval_s": 10}) == 10
    assert interval_for(MetricGroup.LOCKS, d, {"performance_interval_s": 120}) == 120


@pytest.mark.fr("FR-COL-002")
async def test_fr_col_002_timeout_cancels_probe() -> None:
    result = await run_probe(FakeProbe(delay_s=1.0), None, ctx(), timeout_s=0.05)
    assert result.ok is False and result.timed_out is True


@pytest.mark.fr("FR-COL-002")
async def test_fr_col_002_probe_error_is_a_failed_sample() -> None:
    result = await run_probe(FakeProbe(fail=True), None, ctx(), timeout_s=1)
    assert result.ok is False and result.error == "ConnectionError"


@pytest.mark.fr("FR-COL-002")
@pytest.mark.fr("NFR-008")
async def test_fr_col_002_slow_instance_does_not_block_others() -> None:
    started = time.perf_counter()
    results = await run_probes(
        [(FakeProbe(delay_s=1.0), None, ctx()), (FakeProbe(), None, ctx())], timeout_s=0.2
    )
    assert time.perf_counter() - started < 0.8
    assert [r.ok for r in results] == [False, True]


@pytest.mark.fr("FR-COL-003")
def test_fr_col_003_three_failures_mark_down() -> None:
    tracker = AvailabilityTracker(down_after=3)
    iid = uuid4()
    assert tracker.record(iid, ok=False) is False
    assert tracker.record(iid, ok=False) is False
    assert tracker.record(iid, ok=False) is True
    assert tracker.record(iid, ok=True) is False
    assert tracker.is_down(iid) is False
