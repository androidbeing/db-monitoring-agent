"""Discovers engine plugins through Python entry points (ADR 0003)."""

from __future__ import annotations

from importlib.metadata import entry_points

import structlog

from dbsentinel.plugins.protocols import EnginePlugin

ENGINE_GROUP = "dbsentinel.engines"
CHANNEL_GROUP = "dbsentinel.channels"
DETECTOR_GROUP = "dbsentinel.detectors"

log = structlog.get_logger(__name__)


class PluginRegistry:
    def __init__(self) -> None:
        self._engines: dict[str, EnginePlugin] = {}

    def register(self, plugin: EnginePlugin) -> None:
        if not isinstance(plugin, EnginePlugin):
            raise TypeError(f"{plugin!r} does not implement EnginePlugin")
        self._engines[plugin.name] = plugin

    def discover(self) -> None:
        for ep in entry_points(group=ENGINE_GROUP):
            try:
                plugin = ep.load()()
                self.register(plugin)
            except Exception:
                log.exception("plugin_load_failed", entry_point=ep.name)

    def engine(self, name: str) -> EnginePlugin:
        try:
            return self._engines[name]
        except KeyError:
            raise LookupError(f"no engine plugin named {name!r} is installed") from None

    def engines(self) -> dict[str, EnginePlugin]:
        return dict(self._engines)
