"""Alerts and their lifecycle (FR-ALR-002, FR-ALR-007)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from dbsentinel.agent.alerting import AlertEngine, AlertStateError
from dbsentinel.api.deps import Operator, StateDep, Viewer
from dbsentinel.domain.alerts import (
    AckRequest,
    Alert,
    AlertState,
    AlertWithHistory,
    Severity,
    SilenceRequest,
)

router = APIRouter(prefix="/alerts", tags=["alerts"])


def _engine(state: StateDep) -> AlertEngine:
    if state.alert_engine is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="Alerting is not running")
    return state.alert_engine


@router.get("")
def list_alerts(
    state: StateDep,
    _user: Viewer,
    alert_state: AlertState | None = Query(default=None, alias="state"),  # noqa: B008
    severity: Severity | None = None,
    instance_id: UUID | None = None,
    limit: int = Query(default=500, ge=1, le=500),
) -> list[Alert]:
    return state.alerts.list_alerts(
        state=alert_state, severity=severity, instance_id=instance_id, limit=limit
    )


@router.get("/{alert_id}")
def get_alert(alert_id: UUID, state: StateDep, _user: Viewer) -> AlertWithHistory:
    alert = state.alerts.get(alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Alert not found")
    return AlertWithHistory(**alert.model_dump(), history=state.alerts.history(alert_id))


@contextmanager
def _lifecycle_errors() -> Iterator[None]:
    try:
        yield
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Alert not found") from None
    except AlertStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from None


@router.post("/{alert_id}/ack")
def acknowledge_alert(
    alert_id: UUID, state: StateDep, user: Operator, body: AckRequest | None = None
) -> Alert:
    engine = _engine(state)
    with _lifecycle_errors():
        return engine.acknowledge(alert_id, user.email, (body or AckRequest()).note)


@router.post("/{alert_id}/silence")
def silence_alert(alert_id: UUID, body: SilenceRequest, state: StateDep, user: Operator) -> Alert:
    engine = _engine(state)
    with _lifecycle_errors():
        return engine.silence(alert_id, user.email, body.until, body.note)
