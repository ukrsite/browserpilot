"""mock-verify (port 8082): read-only JSON API over the `verify` schema views (role mock_ro), API contracts 11.3.

Only GET routes exist (other methods: 405). The `visible_after_attempt` fault makes a by-id record read return 404
until the k-th attempt at that record, to exercise the verifier's FR-53 retries.
"""

from __future__ import annotations

import hmac
import os

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException as StarletteHTTPException

from mock_app.db import make_engine, session
from mock_app.db.models import verify_customers as vc
from mock_app.db.models import verify_faults as vf
from mock_app.db.models import verify_invoices as vi
from mock_app.db.models import verify_jobs as vj

_CODES = {401: "invalid_api_key", 404: "not_found", 405: "method_not_allowed", 422: "bad_request"}


def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": _CODES.get(status, "error"), "message": message}}, status_code=status)


def _ts(dt) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _customer(row) -> dict:
    return {"id": str(row.id), "name": row.name, "email": row.email, "created_at": _ts(row.created_at)}


def _job(row) -> dict:
    return {"id": str(row.id), "customer_id": str(row.customer_id), "description": row.description,
            "created_at": _ts(row.created_at)}


def _invoice(row) -> dict:
    return {"id": str(row.id), "job_id": str(row.job_id), "invoice_number": row.invoice_number,
            "amount": str(row.amount), "currency": str(row.currency).strip(), "status": str(row.status),
            "created_at": _ts(row.created_at)}


def create_app(engine: AsyncEngine | None = None, api_key: str | None = None) -> FastAPI:
    key = api_key or os.environ.get("MOCK_VERIFY_API_KEY", "")
    if not key:
        raise RuntimeError("MOCK_VERIFY_API_KEY is required")
    engine = engine or make_engine(os.environ["MOCK_RO_DATABASE_URL"])
    app = FastAPI(title="Mock Verify", docs_url=None, redoc_url=None, openapi_url=None)
    attempts: dict[str, int] = {}

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        return _err(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return _err(422, "invalid request parameters")

    def auth(authorization: str | None = Header(default=None)) -> None:
        supplied = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
        if not supplied or not hmac.compare_digest(supplied.encode(), key.encode()):
            raise HTTPException(status_code=401, detail="missing or invalid API key")

    async def hidden_by_fault(request: Request) -> bool:
        """visible_after_attempt: True while this record has not yet been attempted k times."""
        async with session(engine) as db:
            params = await db.scalar(select(vf.c.params).where(vf.c.name == "visible_after_attempt"))
        if params is None:
            attempts.clear()
            return False
        path = request.url.path
        attempts[path] = attempts.get(path, 0) + 1
        return attempts[path] < int(params.get("k", 2))

    @app.get("/healthz")
    @app.get("/verify/v1/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/verify/v1/customers", dependencies=[Depends(auth)])
    async def customers_by_name(name: str = Query(..., min_length=1, max_length=200), email: str | None = Query(None)):
        normalized = " ".join(name.split()).lower()
        stmt = select(vc).where(vc.c.name_normalized == normalized).order_by(vc.c.created_at, vc.c.id)
        if email is not None:
            # case-insensitive like citext and the worker-side match rule (FR-54): the driver may bind
            # a text-typed parameter, which would otherwise resolve to case-sensitive text = text.
            stmt = stmt.where(func.lower(vc.c.email) == email.strip().lower())
        async with session(engine) as db:
            rows = (await db.execute(stmt)).all()
        return {"count": len(rows), "matches": [_customer(r) for r in rows]}

    @app.get("/verify/v1/customers/{customer_id}", dependencies=[Depends(auth)])
    async def customer_by_id(request: Request, customer_id: int):
        if await hidden_by_fault(request):
            return _err(404, "customer not found")
        async with session(engine) as db:
            row = (await db.execute(select(vc).where(vc.c.id == customer_id))).first()
        if row is None:
            return _err(404, "customer not found")
        return _customer(row)

    @app.get("/verify/v1/jobs/{job_id}", dependencies=[Depends(auth)])
    async def job_by_id(request: Request, job_id: int):
        if await hidden_by_fault(request):
            return _err(404, "job not found")
        async with session(engine) as db:
            row = (await db.execute(select(vj).where(vj.c.id == job_id))).first()
        if row is None:
            return _err(404, "job not found")
        return _job(row)

    @app.get("/verify/v1/jobs/{job_id}/invoices", dependencies=[Depends(auth)])
    async def invoices_for_job(job_id: int):
        async with session(engine) as db:
            if (await db.execute(select(vj.c.id).where(vj.c.id == job_id))).first() is None:
                return _err(404, "job not found")
            rows = (await db.execute(
                select(vi).where(vi.c.job_id == job_id).order_by(vi.c.created_at, vi.c.id))).all()
        return {"count": len(rows), "invoices": [_invoice(r) for r in rows]}

    @app.get("/verify/v1/invoices/{invoice_id}", dependencies=[Depends(auth)])
    async def invoice_by_id(request: Request, invoice_id: int):
        if await hidden_by_fault(request):
            return _err(404, "invoice not found")
        async with session(engine) as db:
            row = (await db.execute(select(vi).where(vi.c.id == invoice_id))).first()
        if row is None:
            return _err(404, "invoice not found")
        return _invoice(row)

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("MOCK_VERIFY_HOST", "0.0.0.0"),
                port=int(os.environ.get("MOCK_VERIFY_PORT", "8082")))
