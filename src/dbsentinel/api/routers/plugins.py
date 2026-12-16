"""Installed engine plugins (admin)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from dbsentinel.api.deps import Admin, StateDep

router = APIRouter(prefix="/plugins", tags=["plugins"])


@router.get("")
def list_plugins(state: StateDep, _user: Admin) -> list[dict[str, Any]]:
    return [
        {
            "name": p.name,
            "version": p.version,
            "supported_versions": list(p.supported_versions),
            "capabilities": sorted(c.value for c in p.capabilities),
        }
        for p in state.plugins.engines().values()
    ]
