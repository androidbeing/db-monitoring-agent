"""Liveness and collector health (FR-COL-005)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from dbsentinel import __version__
from dbsentinel.api.deps import Admin, StateDep
from dbsentinel.domain.models import utcnow

router = APIRouter(tags=["health"])


@router.get("/health")
def health(state: StateDep) -> dict[str, Any]:
    return {
        "status": "ok",
        "version": __version__,
        "uptime_s": int((utcnow() - state.started_at).total_seconds()),
    }


@router.get("/health/collector")
def collector_health(state: StateDep, _user: Admin) -> dict[str, Any]:
    now = utcnow()
    lag = {
        key: round((now - last).total_seconds(), 1)
        for key, last in state.collector_last_run.items()
    }
    return {"instances": lag}
