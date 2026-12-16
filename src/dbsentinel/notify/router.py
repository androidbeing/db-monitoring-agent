"""Route alerts to recipients by team and severity (FR-ALR-004)."""

from __future__ import annotations

from dbsentinel.core.config import AlertingSettings


class AlertRouter:
    def __init__(self, settings: AlertingSettings) -> None:
        self.settings = settings

    def recipients(self, team: str, severity: str) -> tuple[str, ...]:
        """Every matching route's recipients, in order, without repeats; the default recipients
        when no route matches."""
        found: list[str] = []
        for route in self.settings.routes:
            if route.team.casefold() == team.casefold() and severity in route.severities:
                found.extend(r for r in route.recipients if r not in found)
        if not found:
            found = list(dict.fromkeys(self.settings.default_recipients))
        return tuple(found)
