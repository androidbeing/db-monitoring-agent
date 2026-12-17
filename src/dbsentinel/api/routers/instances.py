"""Instance inventory (FR-INV-001, FR-INV-003, FR-INV-004), status (FR-HLT-001), metric series
(FR-API-003) and snapshots (FR-API-004)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime

from dbsentinel.api.deps import Admin, StateDep, Viewer
from dbsentinel.domain.models import (
    Engine,
    Environment,
    Instance,
    InstanceCreate,
    InstanceStatus,
    Snapshot,
    utcnow,
)
from dbsentinel.domain.series import (
    DEFAULT_RANGE,
    MAX_BUCKETS,
    MAX_NAMES,
    MAX_RANGE,
    STEPS_S,
    MetricSeries,
    MetricSeriesResponse,
    SnapshotKind,
    bucket_count,
    default_step,
)
from dbsentinel.domain.status import compute_status
from dbsentinel.plugins.protocols import MetricDef

router = APIRouter(prefix="/instances", tags=["instances"])


CHARTABLE_KINDS = frozenset({"gauge", "counter"})
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9_.]{0,99}$")


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _get_or_404(state: StateDep, instance_id: UUID) -> Instance:
    instance = state.instances.get(instance_id)
    if instance is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Instance not found")
    return instance


@router.post("", status_code=status.HTTP_201_CREATED)
def register_instance(body: InstanceCreate, state: StateDep, _user: Admin) -> Instance:
    return state.instances.add(body)


@router.get("")
def list_instances(
    state: StateDep,
    _user: Viewer,
    engine: Engine | None = None,
    environment: Environment | None = None,
    team: str | None = None,
    app: str | None = None,
    tag: str | None = None,
) -> list[Instance]:
    return state.instances.list(engine=engine, environment=environment, team=team, app=app, tag=tag)


@router.get("/{instance_id}")
def get_instance(instance_id: UUID, state: StateDep, _user: Viewer) -> Instance:
    return _get_or_404(state, instance_id)


@router.delete("/{instance_id}")
def disable_instance(instance_id: UUID, state: StateDep, _user: Admin) -> Instance:
    _get_or_404(state, instance_id)
    disabled = state.instances.disable(instance_id)
    assert disabled is not None
    return disabled


@router.get("/{instance_id}/status")
async def instance_status(instance_id: UUID, state: StateDep, _user: Viewer) -> InstanceStatus:
    _get_or_404(state, instance_id)
    return compute_status(instance_id, await state.metrics.latest(instance_id))


def _metric_defs(state: StateDep, engine: Engine) -> dict[str, MetricDef] | None:
    """The engine plugin's metric map, or None when no plugin for the engine is installed."""
    plugin = state.plugins.engines().get(engine.value)
    return None if plugin is None else plugin.metric_map()


def _parse_names(raw: str, defs: dict[str, MetricDef] | None) -> list[str]:
    names = list(dict.fromkeys(n.strip() for n in raw.split(",") if n.strip()))
    if not names:
        raise _unprocessable("names must list at least one metric")
    if len(names) > MAX_NAMES:
        raise _unprocessable(f"names lists {len(names)} metrics; the limit is {MAX_NAMES}")
    for name in names:
        known = (
            _METRIC_NAME.match(name) is not None
            if defs is None
            else name in defs and defs[name].kind in CHARTABLE_KINDS
        )
        if not known:
            raise _unprocessable(f"unknown metric {name!r} for this instance's engine")
    return names


def _resolve_range(
    start: datetime | None, end: datetime | None, step_s: int | None
) -> tuple[datetime, datetime, int]:
    end = end or utcnow()
    start = start or end - DEFAULT_RANGE
    if start >= end:
        raise _unprocessable("from must be before to")
    if end - start > MAX_RANGE:
        raise _unprocessable("the range can be at most 90 days")
    if step_s is None:
        return start, end, default_step(start, end)
    if step_s not in STEPS_S:
        raise _unprocessable(f"step must be one of {', '.join(map(str, STEPS_S))} seconds")
    if bucket_count(start, end, step_s) > MAX_BUCKETS:
        raise _unprocessable(f"step {step_s} gives more than {MAX_BUCKETS} buckets for this range")
    return start, end, step_s


@router.get("/{instance_id}/metrics", response_model_by_alias=True)
async def instance_metrics(
    instance_id: UUID,
    state: StateDep,
    _user: Viewer,
    names: Annotated[str, Query(description="Comma-separated metric names, 1 to 50")],
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    step: Annotated[int | None, Query(description="Bucket width in seconds")] = None,
    labelled: Annotated[bool, Query(description="Include per table and replica series")] = False,
) -> MetricSeriesResponse:
    """Bucketed time series for charts (FR-API-003, ADR 0014)."""
    instance = _get_or_404(state, instance_id)
    defs = _metric_defs(state, instance.engine)
    metrics = _parse_names(names, defs)
    start, end, step_s = _resolve_range(start, end, step)
    result = await state.metrics.series(instance_id, metrics, start, end, step_s, labelled=labelled)
    by_metric: dict[str, list[MetricSeries]] = {m: [] for m in metrics}
    for data in result.series:
        if data.metric not in by_metric:
            continue
        d = (defs or {}).get(data.metric)
        by_metric[data.metric].append(
            MetricSeries(
                **data.model_dump(),
                unit=d.unit if d else None,
                group=d.group if d else None,
            )
        )
    series: list[MetricSeries] = []
    for metric, found in by_metric.items():
        found.sort(key=lambda s: (bool(s.labels), sorted(s.labels.items())))
        if not found or found[0].labels:
            d = (defs or {}).get(metric)
            found.insert(
                0,
                MetricSeries(
                    metric=metric, unit=d.unit if d else None, group=d.group if d else None
                ),
            )
        series.extend(found)
    return MetricSeriesResponse(
        instance_id=instance_id,
        from_=start,
        to=end,
        step_s=step_s,
        source=result.source,
        series=series,
    )


@router.get("/{instance_id}/snapshots/{kind}")
async def instance_snapshot(
    instance_id: UUID,
    kind: SnapshotKind,
    state: StateDep,
    _user: Viewer,
    at: AwareDatetime | None = None,
) -> Snapshot:
    """Newest snapshot of a kind at or before `at` (FR-API-004)."""
    _get_or_404(state, instance_id)
    snap = await state.metrics.latest_snapshot(instance_id, kind.value, at)
    if snap is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No {kind.value} snapshot")
    return snap
