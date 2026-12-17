"""Instance status from rules (FR-HLT-001) and down detection (FR-COL-003)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from dbsentinel.domain.models import InstanceStatus, Status


@dataclass(frozen=True)
class StatusRule:
    """A named condition on the latest metric values that sets a status when it holds."""

    name: str
    status: Status
    condition: Callable[[Mapping[str, float]], bool]


DEFAULT_RULES: tuple[StatusRule, ...] = (
    StatusRule("instance down", Status.RED, lambda m: m.get("up", 1.0) < 1.0),
    StatusRule(
        "connections above 95%", Status.RED, lambda m: m.get("connections_used_pct", 0.0) > 95
    ),
    StatusRule(
        "connections above 80%", Status.AMBER, lambda m: m.get("connections_used_pct", 0.0) > 80
    ),
    StatusRule("replica lag above 300 s", Status.RED, lambda m: m.get("replica_lag_s", 0.0) > 300),
    StatusRule("replica lag above 60 s", Status.AMBER, lambda m: m.get("replica_lag_s", 0.0) > 60),
    StatusRule("storage above 90%", Status.RED, lambda m: m.get("storage_used_pct", 0.0) > 90),
    StatusRule("storage above 80%", Status.AMBER, lambda m: m.get("storage_used_pct", 0.0) > 80),
)

_SEVERITY = {Status.UNKNOWN: 0, Status.GREEN: 1, Status.AMBER: 2, Status.RED: 3}


def compute_status(
    instance_id: UUID,
    latest: Mapping[str, float],
    rules: tuple[StatusRule, ...] = DEFAULT_RULES,
) -> InstanceStatus:
    """Worst status among the rules that fire; green when none fire; unknown with no data.

    The reasons list names every rule that fired (FR-HLT-001 acceptance criteria).
    """
    if not latest:
        return InstanceStatus(instance_id=instance_id, status=Status.UNKNOWN, reasons=["no data"])
    fired = [rule for rule in rules if rule.condition(latest)]
    status = max((r.status for r in fired), key=_SEVERITY.__getitem__, default=Status.GREEN)
    return InstanceStatus(instance_id=instance_id, status=status, reasons=[r.name for r in fired])


class AvailabilityTracker:
    """Counts consecutive failed health probes per instance (FR-COL-003)."""

    def __init__(self, down_after: int = 3) -> None:
        self.down_after = down_after
        self._failures: dict[UUID, int] = {}

    def record(self, instance_id: UUID, *, ok: bool) -> bool:
        """Record one health probe; return True when the instance is now considered down."""
        if ok:
            self._failures[instance_id] = 0
            return False
        self._failures[instance_id] = self._failures.get(instance_id, 0) + 1
        return self._failures[instance_id] >= self.down_after

    def failures(self, instance_id: UUID) -> int:
        return self._failures.get(instance_id, 0)

    def is_down(self, instance_id: UUID) -> bool:
        return self._failures.get(instance_id, 0) >= self.down_after
