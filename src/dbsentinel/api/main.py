"""FastAPI application factory.

Run with `dbsentinel-api` or `uvicorn --factory dbsentinel.api.main:create_app`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from dbsentinel import __version__
from dbsentinel.agent.alerting import AlertEngine
from dbsentinel.api.routers import (
    alert_rules,
    alerts,
    auth,
    health,
    instances,
    metrics_catalog,
    plugins,
)
from dbsentinel.api.state import AppState, User
from dbsentinel.collectors.scheduler import CollectionScheduler
from dbsentinel.collectors.service import CollectionService
from dbsentinel.core.config import Settings, get_settings
from dbsentinel.core.logging import configure_logging
from dbsentinel.core.secrets import build_resolver
from dbsentinel.core.security import hash_password
from dbsentinel.domain.models import Role
from dbsentinel.notify.channels import EmailChannel

API_PREFIX = "/api/v1"


def _bootstrap_admin(state: AppState) -> None:
    s = state.settings
    if state.users or not (s.bootstrap_admin_email and s.bootstrap_admin_password):
        return
    state.users[s.bootstrap_admin_email] = User(
        email=s.bootstrap_admin_email,
        password_hash=hash_password(s.bootstrap_admin_password.get_secret_value()),
        role=Role.ADMIN,
    )


def _build_engine(state: AppState) -> AlertEngine:
    s = state.settings
    return AlertEngine(
        state.alerts, state.instances, state.metrics, s.alerting, EmailChannel(s.smtp)
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    state = AppState(settings=settings)
    state.plugins.discover()
    _bootstrap_admin(state)
    if settings.alerting.default_rules:
        state.alerts.seed_builtin_rules()
    state.alert_engine = _build_engine(state)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        async with AsyncExitStack() as stack:
            if settings.metric_store == "postgres":
                from dbsentinel.storage.pg_store import PostgresMetricStore

                store = await PostgresMetricStore.connect(settings.store_dsn)
                stack.push_async_callback(store.close)
                state.metrics = store
            engine = state.alert_engine
            assert engine is not None
            engine.metrics = state.metrics  # the store the lifespan settled on
            if settings.collector_enabled:
                scheduler = CollectionScheduler(settings.collection)
                service = CollectionService(
                    state.instances,
                    state.plugins,
                    build_resolver(settings.secrets_provider, settings.aws_region),
                    state.metrics,
                    settings.collection,
                    settings.retention,
                    scheduler=scheduler,
                    last_run=state.collector_last_run,
                    on_down=engine.on_instance_down,
                )
                scheduler.schedule_every(
                    "alert-evaluation", settings.alerting.evaluation_interval_s, engine.evaluate_all
                )
                service.start()
                stack.push_async_callback(service.shutdown)
            yield

    app = FastAPI(
        title="DB Sentinel API",
        version=__version__,
        description="Read-only database monitoring agent. See specs/ for requirements.",
        lifespan=lifespan,
    )
    app.state.dbsentinel = state
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def problem_details(request: Request, exc: HTTPException) -> JSONResponse:
        """Errors follow RFC 9457 problem details."""
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "type": "about:blank",
                "title": str(exc.detail),
                "status": exc.status_code,
                "instance": request.url.path,
            },
            media_type="application/problem+json",
            headers=exc.headers,
        )

    for router in (
        health.router,
        auth.router,
        instances.router,
        alert_rules.router,
        alerts.router,
        metrics_catalog.router,
        plugins.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


def run() -> None:
    import uvicorn

    uvicorn.run("dbsentinel.api.main:create_app", factory=True, host="0.0.0.0", port=8000)  # noqa: S104
