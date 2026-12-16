"""Instance inventory (FR-INV-001, FR-INV-003, FR-INV-004) and status (FR-HLT-001)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from dbsentinel.api.deps import Admin, StateDep, Viewer
from dbsentinel.domain.models import (
    Engine,
    Environment,
    Instance,
    InstanceCreate,
    InstanceStatus,
)
from dbsentinel.domain.status import compute_status

router = APIRouter(prefix="/instances", tags=["instances"])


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
