"""`/__test__/*` routes guarded by X-Test-Token. S1 ships `reset` and `counts`; faults etc. arrive with S4."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from mock_app.db import make_engine, session
from mock_app.db.models import AppSession, Customer

if TYPE_CHECKING:
    from mock_app.ui.app import Settings

SEED_VERSION = "1"
ACTIVE_SESSION_WINDOW = timedelta(seconds=30)


def build_router(settings: Settings, rw_engine: AsyncEngine) -> APIRouter:
    test_engine = make_engine(settings.test_url) if settings.test_url else None

    def guard(x_test_token: str | None = Header(default=None)) -> None:
        # Fail closed: no configured token means every call is refused.
        if not settings.test_token or not x_test_token or not hmac.compare_digest(
            x_test_token.encode(), settings.test_token.encode()
        ):
            raise HTTPException(status_code=401, detail="invalid test token")

    router = APIRouter(prefix="/__test__", dependencies=[Depends(guard)])

    @router.post("/reset")
    async def reset(force: bool = Query(default=False)):
        if test_engine is None:
            raise HTTPException(status_code=503, detail="MOCK_TEST_DATABASE_URL not configured")
        if not force:
            async with session(rw_engine) as db:
                active = await db.scalar(
                    select(func.count()).select_from(AppSession).where(
                        AppSession.last_seen_at > datetime.now(UTC) - ACTIVE_SESSION_WINDOW
                    )
                )
            if active:
                from fastapi.responses import JSONResponse

                return JSONResponse({"error": {"code": "active_sessions"}}, status_code=409)
        async with test_engine.begin() as conn:
            await conn.execute(text("SELECT public.test_reset()"))
        return {"reset": True, "seed_version": SEED_VERSION}

    @router.get("/counts")
    async def counts():
        async with session(rw_engine) as db:
            n = await db.scalar(select(func.count()).select_from(Customer)) or 0
            jobs = (await db.execute(text("SELECT count(*) FROM public.jobs"))).scalar_one()
            inv = (await db.execute(
                text("SELECT status::text, count(*) FROM public.invoices GROUP BY 1")
            )).all()
        return {"customers": n, "jobs": jobs, "invoices": sum(c for _, c in inv),
                "invoices_by_status": {s: c for s, c in inv}}

    return router
