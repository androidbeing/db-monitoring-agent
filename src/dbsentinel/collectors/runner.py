"""Runs plugin probes with a hard timeout (FR-COL-002) and isolation (NFR-008)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import structlog

from dbsentinel.domain.models import Sample, Snapshot
from dbsentinel.plugins.protocols import CapabilityGap, Probe, ProbeContext

log = structlog.get_logger(__name__)


@dataclass
class ProbeResult:
    ok: bool
    items: list[Sample | Snapshot] = field(default_factory=list)
    error: str | None = None
    timed_out: bool = False
    gap: str | None = None  # a missing extension or permission, not a failure


async def run_probe(probe: Probe, conn: Any, ctx: ProbeContext, timeout_s: float) -> ProbeResult:
    """Run one probe; a probe past its timeout is cancelled and recorded as a failed sample."""
    try:
        items = await asyncio.wait_for(probe.collect(conn, ctx), timeout=timeout_s)
    except CapabilityGap as gap:
        return ProbeResult(ok=True, gap=str(gap))
    except TimeoutError:
        log.warning("probe_timeout", instance_id=str(ctx.instance_id), group=probe.group)
        return ProbeResult(ok=False, error="timeout", timed_out=True)
    except Exception as exc:
        log.warning(
            "probe_failed", instance_id=str(ctx.instance_id), group=probe.group, error=str(exc)
        )
        return ProbeResult(ok=False, error=type(exc).__name__)
    return ProbeResult(ok=True, items=items)


async def run_probes(
    jobs: list[tuple[Probe, Any, ProbeContext]], timeout_s: float
) -> list[ProbeResult]:
    """Run probes for many instances concurrently, so one slow instance never delays others."""
    return list(await asyncio.gather(*(run_probe(p, c, x, timeout_s) for p, c, x in jobs)))
