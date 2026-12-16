"""Instance registry. In-memory for now; moves to SQLAlchemy on the agent store (ADR 0002)."""

from __future__ import annotations

from uuid import UUID

from dbsentinel.domain.models import Instance, InstanceCreate


class InstanceRepository:
    def __init__(self) -> None:
        self._items: dict[UUID, Instance] = {}

    def add(self, data: InstanceCreate) -> Instance:
        instance = Instance(**data.model_dump())
        self._items[instance.id] = instance
        return instance

    def get(self, instance_id: UUID) -> Instance | None:
        return self._items.get(instance_id)

    def list(
        self,
        *,
        engine: str | None = None,
        environment: str | None = None,
        team: str | None = None,
        app: str | None = None,
        tag: str | None = None,
        include_disabled: bool = False,
    ) -> list[Instance]:
        """FR-INV-003: filters combine with AND. tag is "key=value"."""
        tag_key, _, tag_value = (tag or "").partition("=")
        result = []
        for i in self._items.values():
            if not include_disabled and not i.enabled:
                continue
            if engine and i.engine != engine:
                continue
            if environment and i.environment != environment:
                continue
            if team and i.team != team:
                continue
            if app and app not in i.apps:
                continue
            if tag and i.tags.get(tag_key) != tag_value:
                continue
            result.append(i)
        return sorted(result, key=lambda i: i.name)

    def disable(self, instance_id: UUID) -> Instance | None:
        """FR-INV-004: disable without deleting, so history stays queryable."""
        instance = self._items.get(instance_id)
        if instance is None:
            return None
        instance.enabled = False
        return instance
