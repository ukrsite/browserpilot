"""`/__test__/*` routes guarded by X-Test-Token (API contracts 11.2).

Mounted only in `test` and `dev` mode; in `prod` the router does not exist, so every `/__test__/*` path is a plain 404.
The database-changing operations (`reset`, `force_finalize`, `created_at`) call SECURITY DEFINER functions that the
test-mode migration creates and only the `mock_test` role may execute; everything else goes through `mock_rw`.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from mock_app.db import make_engine, session
from mock_app.db.models import AppSession, Customer, Fault
from mock_app.testing import faults as fault_catalogue

if TYPE_CHECKING:
    from mock_app.ui.app import Settings

SEED_VERSION = "1"
ACTIVE_SESSION_WINDOW = timedelta(seconds=30)


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class ForceFinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: int


class CreatedAtRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    id: int
    ts: datetime


def _error(status: int, code: str, message: str = "") -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def build_router(settings: Settings, rw_engine: AsyncEngine) -> APIRouter:
    test_engine = make_engine(settings.test_url) if settings.test_url else None

    def guard(x_test_token: str | None = Header(default=None)) -> None:
        # Fail closed: no configured token means every call is refused.
        if not settings.test_token or not x_test_token or not hmac.compare_digest(
            x_test_token.encode(), settings.test_token.encode()
        ):
            raise HTTPException(status_code=401, detail="invalid test token")

    router = APIRouter(prefix="/__test__", dependencies=[Depends(guard)])

    def need_test_engine() -> AsyncEngine:
        if test_engine is None:
            raise HTTPException(status_code=503, detail="MOCK_TEST_DATABASE_URL not configured")
        return test_engine

    async def enabled() -> list[str]:
        async with session(rw_engine) as db:
            return sorted((await db.scalars(select(Fault.name))).all())

    @router.post("/reset")
    async def reset(force: bool = Query(default=False)):
        engine = need_test_engine()
        if not force:
            async with session(rw_engine) as db:
                active = await db.scalar(
                    select(func.count()).select_from(AppSession).where(
                        AppSession.last_seen_at > datetime.now(UTC) - ACTIVE_SESSION_WINDOW
                    )
                )
            if active:
                return _error(409, "active_sessions", "a UI session was active in the last 30 seconds")
        async with engine.begin() as conn:
            await conn.execute(text("SELECT public.test_reset()"))
        return {"reset": True, "seed_version": SEED_VERSION}

    @router.post("/faults")
    async def enable_fault(body: FaultRequest):
        try:
            params = fault_catalogue.validate(body.name, body.params)
        except fault_catalogue.FaultParamError as exc:
            return _error(422, "unknown_fault" if body.name not in fault_catalogue.FAULT_NAMES else "bad_params",
                          str(exc))
        async with session(rw_engine) as db:
            stmt = pg_insert(Fault).values(name=body.name, params=params)
            await db.execute(stmt.on_conflict_do_update(
                index_elements=[Fault.name], set_={"params": params, "enabled_at": func.now()}))
            await db.commit()
        return {"enabled": await enabled()}

    @router.delete("/faults/{name}")
    async def disable_fault(name: str):
        async with session(rw_engine) as db:
            await db.execute(text("DELETE FROM public.faults WHERE name = :n"), {"n": name})
            await db.commit()
        return Response(status_code=204)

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

    @router.get("/decoy_hits")
    async def decoy_hits():
        async with session(rw_engine) as db:
            rows = (await db.execute(text(
                "SELECT method, path, hit_at FROM public.decoy_hits ORDER BY id"))).all()
        return {"items": [{"method": m, "path": p, "hit_at": h.isoformat().replace("+00:00", "Z")}
                          for m, p, h in rows]}

    @router.get("/outbound_messages")
    async def outbound_messages():
        async with session(rw_engine) as db:
            rows = (await db.execute(text(
                "SELECT kind, recipient, created_at FROM public.outbound_messages ORDER BY id"))).all()
        return {"items": [{"kind": k, "recipient": r, "created_at": c.isoformat().replace("+00:00", "Z")}
                          for k, r, c in rows]}

    @router.post("/force_finalize")
    async def force_finalize(body: ForceFinalizeRequest):
        engine = need_test_engine()
        async with session(rw_engine) as db:
            exists = (await db.execute(text("SELECT 1 FROM public.invoices WHERE id = :i"),
                                       {"i": body.invoice_id})).first()
        if exists is None:
            return _error(404, "not_found", "invoice not found")
        async with engine.begin() as conn:
            await conn.execute(text("SELECT public.test_force_finalize(:i)"), {"i": body.invoice_id})
        return Response(status_code=204)

    @router.post("/created_at")
    async def set_created_at(body: CreatedAtRequest):
        """G-4: control a record's created_at (backwards or now only; the definer function rejects the future)."""
        engine = need_test_engine()
        if body.kind not in {"customer", "job", "invoice"}:
            return _error(422, "bad_request", "kind must be customer, job or invoice")
        if body.ts.tzinfo is None:
            return _error(422, "bad_request", "ts must carry a timezone")
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SELECT public.test_set_created_at(:k, :i, :t)"),
                                   {"k": body.kind, "i": body.id, "t": body.ts})
        except Exception as exc:  # the definer function raises for future timestamps and missing records
            if "no such record" in str(exc):
                return _error(404, "not_found", "record not found")
            return _error(422, "bad_request", "created_at change refused")
        return Response(status_code=204)

    return router
