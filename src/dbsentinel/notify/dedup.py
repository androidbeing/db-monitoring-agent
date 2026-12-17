"""Deduplication and rate limiting of notifications (FR-ALR-003)."""

from __future__ import annotations

from datetime import datetime, timedelta


def within_window(last_sent: datetime | None, now: datetime, window: timedelta) -> bool:
    """True when a notification for the same key went out less than `window` ago."""
    return last_sent is not None and now - last_sent < window


class Deduplicator:
    """The same alert key notifies at most once per window while it is firing."""

    def __init__(self, window: timedelta = timedelta(minutes=15)) -> None:
        self.window = window
        self._last_sent: dict[str, datetime] = {}

    def should_send(self, dedup_key: str, now: datetime) -> bool:
        if within_window(self._last_sent.get(dedup_key), now, self.window):
            return False
        self._last_sent[dedup_key] = now
        return True

    def resolve(self, dedup_key: str) -> None:
        """Forget a key once its alert resolves, so a new firing notifies straight away."""
        self._last_sent.pop(dedup_key, None)
