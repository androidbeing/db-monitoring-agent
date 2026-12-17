"""Alert rules (FR-ALR-001, FR-ALR-007)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import ValidationError

from dbsentinel.api.deps import Operator, StateDep, Viewer
from dbsentinel.domain.alerts import AlertRule, AlertRuleCreate, AlertRulePatch
from dbsentinel.storage.alert_repo import AVAILABILITY_METRIC, DuplicateRuleError

router = APIRouter(prefix="/alert-rules", tags=["alerts"])


@router.get("")
def list_rules(state: StateDep, _user: Viewer) -> list[AlertRule]:
    return state.alerts.list_rules()


@router.post("", status_code=status.HTTP_201_CREATED)
def create_rule(body: AlertRuleCreate, state: StateDep, _user: Operator) -> AlertRule:
    try:
        return state.alerts.add_rule(body)
    except DuplicateRuleError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None


@router.patch("/{rule_id}")
def update_rule(rule_id: UUID, body: AlertRulePatch, state: StateDep, _user: Operator) -> AlertRule:
    rule = state.alerts.get_rule(rule_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    changes = body.model_dump(exclude_unset=True)
    if rule.builtin and rule.metric == AVAILABILITY_METRIC and changes.get("enabled") is False:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="The instance down rule cannot be disabled"
        )
    try:
        updated = AlertRule.model_validate({**rule.model_dump(), **changes})
    except ValidationError as exc:
        reason = exc.errors()[0]["msg"].removeprefix("Value error, ")
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=reason) from None
    return state.alerts.replace_rule(updated)
