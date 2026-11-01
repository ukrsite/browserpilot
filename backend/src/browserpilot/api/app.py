# ruff: noqa: E501
"""FastAPI app factory and uvicorn entry point (`python -m browserpilot.api.app`)."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from browserpilot.api import errors, rate_limit
from browserpilot.api.middleware import ApiMiddleware
from browserpilot.api.routers import (
    approvals,
    audit,
    auth,
    health,
    profiles,
    providers,
    tasks,
    verification,
)
from browserpilot.api.settings import ApiSettings
from browserpilot.db.engine import current_role, make_engine

EXPECTED_ROLE = "bp_api"


async def self_check(engine) -> None:  # noqa: ANN001
    """Minimal startup self-check (S6 owns the full one): the connection must be role bp_api."""
    async with engine.connect() as conn:
        role = await current_role(conn)
    if role != EXPECTED_ROLE:
        raise RuntimeError(
            f"API refuses to start: connected as database role {role!r}, expected {EXPECTED_ROLE!r}"
        )


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings.from_env()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url.get_secret_value())
        try:
            await self_check(engine)
        except BaseException:
            await engine.dispose()
            raise
        app.state.engine = engine
        purge_task = asyncio.create_task(rate_limit.purge_loop(engine))
        try:
            yield
        finally:
            purge_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await purge_task
            await engine.dispose()

    app = FastAPI(
        title="BrowserPilot API",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    errors.install(app)

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    async def _db_down(request: Request, exc: DBAPIError):  # noqa: ANN202
        return errors.envelope(
            503,
            "SERVICE_UNAVAILABLE",
            "The service is temporarily unavailable.",
            request_id=getattr(request.state, "request_id", None),
        )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(tasks.router)
    app.include_router(tasks.snapshots_router)
    app.include_router(approvals.router)
    app.include_router(audit.router)
    app.include_router(verification.router)
    app.include_router(providers.router)
    app.include_router(profiles.router)
    app.add_middleware(ApiMiddleware, max_body_bytes=settings.max_body_bytes)
    return app


def main() -> None:
    import uvicorn

    uvicorn.run(
        "browserpilot.api.app:create_app",
        factory=True,
        host=os.environ.get("BP_API_HOST", "0.0.0.0"),  # noqa: S104
        port=int(os.environ.get("BP_API_PORT", "8000")),
        log_level="info",
    )


if __name__ == "__main__":
    main()
