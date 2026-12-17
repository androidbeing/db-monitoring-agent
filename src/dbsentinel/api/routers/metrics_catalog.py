"""Metric catalog of the installed engine plugins (FR-API-005)."""

from __future__ import annotations

from fastapi import APIRouter

from dbsentinel.api.deps import StateDep, Viewer
from dbsentinel.domain.series import MetricCatalogEntry

router = APIRouter(prefix="/metrics", tags=["metrics"])

_GROUP_ORDER = {
    "health": 0,
    "connections": 1,
    "throughput": 2,
    "queries": 3,
    "latency": 4,
    "locks": 5,
    "cache_io": 6,
    "replication": 7,
    "capacity": 8,
    "maintenance": 9,
    "errors": 10,
}


@router.get("/catalog")
def metric_catalog(state: StateDep, _user: Viewer) -> list[MetricCatalogEntry]:
    entries: dict[str, MetricCatalogEntry] = {}
    for engine, plugin in sorted(state.plugins.engines().items()):
        for name, d in plugin.metric_map().items():
            if name in entries:
                entries[name].engines.append(engine)
                continue
            entries[name] = MetricCatalogEntry(
                name=name,
                group=d.group,
                unit=d.unit,
                kind=d.kind,
                source=d.source,
                engines=[engine],
            )
    return sorted(entries.values(), key=lambda e: (_GROUP_ORDER.get(e.group.value, 99), e.name))
