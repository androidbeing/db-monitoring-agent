"""FastAPI application factory.

Run with `dbsentinel-api` or `uvicorn --factory dbsentinel.api.main:create_app`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from dbsentinel import __version__
from dbsentinel.api.routers import auth, health, instances, plugins
from dbsentinel.api.state import AppState, User
from dbsentinel.core.config import Settings, get_settings
from dbsentinel.core.logging import configure_logging
from dbsentinel.core.security import hash_password
from dbsentinel.domain.models import Role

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


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    state = AppState(settings=settings)
    state.plugins.discover()
    _bootstrap_admin(state)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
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

    for router in (health.router, auth.router, instances.router, plugins.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


def run() -> None:
    import uvicorn

    uvicorn.run("dbsentinel.api.main:create_app", factory=True, host="0.0.0.0", port=8000)  # noqa: S104
