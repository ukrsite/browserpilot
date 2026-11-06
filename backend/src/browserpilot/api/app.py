# ruff: noqa: E501
"""FastAPI app factory and uvicorn entry point (`python -m browserpilot.api.app`)."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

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
from browserpilot.observability.redaction import install_json_logging

EXPECTED_ROLE = "bp_api"

# sqlstates that mean "the server is not answering": admin/crash shutdown and reconnect-refused states
_SQLSTATE_DOWN = frozenset({"57P01", "57P02", "57P03"})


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
    # TC-N.16: stdout JSON lines with the bound ids. Called from the factory, i.e. AFTER uvicorn's
    # startup dictConfig (Config.__init__ runs before the app is loaded), so the handler stripping
    # below sticks; programmatic entry points additionally pass log_config=None.
    install_json_logging()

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

    @app.exception_handler(DBAPIError)
    @app.exception_handler(PoolTimeoutError)
    async def _db_down(request: Request, exc: Exception):  # noqa: ANN202
        # a server that stopped answering surfaces as a plain DBAPIError wrapping the asyncpg
        # shutdown/connection exception, or a raw OSError on reconnect (TC-2.12): 503. Other DB errors
        # (integrity, programming) stay bugs -> 500, never a false "unavailable" promise (C11-clean:
        # the driver type is sniffed structurally, never imported here).
        orig = getattr(exc, "orig", None)
        sqlstate = str(getattr(orig, "sqlstate", "") or "")
        unreachable = isinstance(
            exc, (OperationalError, InterfaceError, PoolTimeoutError)
        ) or isinstance(orig, OSError) or sqlstate.startswith("08") or sqlstate in _SQLSTATE_DOWN
        return errors.envelope(
            503 if unreachable else 500,
            "SERVICE_UNAVAILABLE" if unreachable else "INTERNAL_ERROR",
            "The service is temporarily unavailable." if unreachable else "Internal error.",
            request_id=getattr(request.state, "request_id", None),
        )

    @app.exception_handler(OSError)
    async def _connect_os_error(request: Request, exc: OSError):  # noqa: ANN202
        # asyncpg lets connect-stage socket failures surface RAW -- SQLAlchemy translates only DBAPI
        # exceptions: a stopped postgres container takes its DNS record with it (gaierror), a socket in
        # TIME_WAIT refuses (ConnectionRefusedError), and asyncio's timeout IS TimeoutError since 3.11.
        # The only per-request socket work the api does is talking to postgres, so any OSError here is
        # the database not answering -- 503 (TC-2.12).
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
        log_config=None,  # N.16: keep uvicorn's plain-text dictConfig out; create_app owns the format
    )


if __name__ == "__main__":
    main()
