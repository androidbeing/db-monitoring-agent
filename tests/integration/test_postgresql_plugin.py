"""Runs the PostgreSQL plugin against a real PostgreSQL 18 (CI starts one as a service).

Set DBSENTINEL_TEST_PG_DSN to run locally, for example against `docker compose up sample-pg`.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import SecretStr

from dbsentinel.plugins.protocols import InstanceConfig, ProbeContext
from dbsentinel_postgresql.plugin import PostgresPlugin

DSN = os.environ.get("DBSENTINEL_TEST_PG_DSN")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="DBSENTINEL_TEST_PG_DSN is not set"),
]


@pytest.mark.fr("FR-INV-002")
async def test_fr_inv_002_privilege_check_reports_version_and_grants() -> None:
    plugin = PostgresPlugin()
    cfg = InstanceConfig(instance_id=uuid4(), host="localhost", port=5432, database="postgres")
    conn = await plugin.connect(cfg, SecretStr(DSN or ""))
    try:
        report = await plugin.check_privileges(conn)
    finally:
        await conn.close()
    assert report.version and "PostgreSQL 18" in report.version
    # The CI service logs in as a superuser, which the check must flag.
    assert "superuser" in report.excess_privileges and report.flagged


@pytest.mark.fr("FR-COL-001")
async def test_fr_col_001_health_and_connection_probes_collect() -> None:
    plugin = PostgresPlugin()
    iid = uuid4()
    cfg = InstanceConfig(instance_id=iid, host="localhost", port=5432, database="postgres")
    conn = await plugin.connect(cfg, SecretStr(DSN or ""))
    ctx = ProbeContext(instance_id=iid, now=datetime.now(UTC), statement_timeout_s=5)
    try:
        metrics = {s.metric: s.value for p in plugin.probes() for s in await p.collect(conn, ctx)}  # type: ignore[union-attr]
    finally:
        await conn.close()
    assert metrics["up"] == 1.0
    assert 0 <= metrics["connections_used_pct"] <= 100
