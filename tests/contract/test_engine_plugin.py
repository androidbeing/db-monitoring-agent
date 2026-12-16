"""Plugin contract suite: every engine plugin must pass these (Rules for plugins)."""

from __future__ import annotations

import re

import pytest

from dbsentinel.plugins.protocols import EnginePlugin, Probe
from dbsentinel.plugins.registry import PluginRegistry


def installed_plugins() -> list[EnginePlugin]:
    registry = PluginRegistry()
    registry.discover()
    return list(registry.engines().values())


def test_postgresql_plugin_is_discovered_by_entry_point() -> None:
    assert "postgresql" in [p.name for p in installed_plugins()]


@pytest.mark.parametrize("plugin", installed_plugins(), ids=lambda p: p.name)
def test_plugin_implements_the_contract(plugin: EnginePlugin) -> None:
    assert isinstance(plugin, EnginePlugin)
    assert plugin.supported_versions, "plugins must declare supported engine versions"
    probes = plugin.probes()
    assert probes and all(isinstance(p, Probe) for p in probes)
    assert all(p.default_interval_s > 0 for p in probes)
    names = set(plugin.metric_map())
    assert {"up", "probe_latency_ms"} <= names, "every plugin reports the health metrics"


def test_registry_rejects_objects_that_are_not_plugins() -> None:
    with pytest.raises(TypeError):
        PluginRegistry().register(object())  # type: ignore[arg-type]


WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|alter|create|drop|truncate|grant|revoke|copy|vacuum|analyze"
    r"|set|reset|lock|call|do|pg_terminate_backend|pg_cancel_backend|pg_stat_reset\w*"
    r"|pg_reload_conf|pg_sleep)\b"
)


@pytest.mark.fr("FR-COL-004")
def test_fr_col_004_postgres_probes_read_only_statistics_views() -> None:
    from dbsentinel.core.config import CollectionDefaults
    from dbsentinel_postgresql import sql

    assert CollectionDefaults().max_connections_per_instance == 1
    assert len(sql.ALL_QUERIES) >= 15, "every query the plugin runs is listed in sql.py"
    for name, query in sql.ALL_QUERIES.items():
        lowered = " ".join(query.lower().split())
        assert lowered.startswith("select"), name
        assert ";" not in lowered, f"{name} must be a single statement"
        found = WRITE_WORDS.search(lowered)
        assert found is None, f"{name} contains {found.group(0) if found else ''!r}"
