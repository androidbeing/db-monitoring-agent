"""Deduplication and rate limiting of notifications (FR-ALR-003)."""

from __future__ import annotations

from datetime import datetime, timedelta


class Deduplicator:
    """The same alert key notifies at most once per window while it is firing."""

    def __init__(self, window: timedelta = timedelta(minutes=15)) -> None:
        self.window = window
        self._last_sent: dict[str, datetime] = {}

    def should_send(self, dedup_key: str, now: datetime) -> bool:
        last = self._last_sent.get(dedup_key)
        if last is not None and now - last < self.window:
            return False
        self._last_sent[dedup_key] = now
        return True

    def resolve(self, dedup_key: str) -> None:
        """Forget a key once its alert resolves, so a new firing notifies straight away."""
        self._last_sent.pop(dedup_key, None)
