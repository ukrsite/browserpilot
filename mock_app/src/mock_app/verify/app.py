"""mock-verify (port 8082): read-only JSON API over the `verify` schema views (role mock_ro)."""

from __future__ import annotations

import hmac
import os

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException as StarletteHTTPException

from mock_app.db import make_engine, session
from mock_app.db.models import verify_customers as vc

_CODES = {401: "invalid_api_key", 404: "not_found", 405: "method_not_allowed", 422: "bad_request"}


def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": _CODES.get(status, "error"), "message": message}}, status_code=status)


def _ts(dt) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _customer(row) -> dict:
    return {"id": str(row.id), "name": row.name, "email": row.email, "created_at": _ts(row.created_at)}


def create_app(engine: AsyncEngine | None = None, api_key: str | None = None) -> FastAPI:
    key = api_key or os.environ.get("MOCK_VERIFY_API_KEY", "")
    if not key:
        raise RuntimeError("MOCK_VERIFY_API_KEY is required")
    engine = engine or make_engine(os.environ["MOCK_RO_DATABASE_URL"])
    app = FastAPI(title="Mock Verify", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        return _err(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return _err(422, "invalid request parameters")

    def auth(authorization: str | None = Header(default=None)) -> None:
        supplied = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
        if not supplied or not hmac.compare_digest(supplied.encode(), key.encode()):
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="missing or invalid API key")

    @app.get("/healthz")
    @app.get("/verify/v1/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/verify/v1/customers", dependencies=[Depends(auth)])
    async def customers_by_name(name: str = Query(..., min_length=1, max_length=200), email: str | None = Query(None)):
        normalized = " ".join(name.split()).lower()
        stmt = select(vc).where(vc.c.name_normalized == normalized).order_by(vc.c.created_at, vc.c.id)
        if email is not None:
            stmt = stmt.where(vc.c.email == email)
        async with session(engine) as db:
            rows = (await db.execute(stmt)).all()
        return {"count": len(rows), "matches": [_customer(r) for r in rows]}

    @app.get("/verify/v1/customers/{customer_id}", dependencies=[Depends(auth)])
    async def customer_by_id(customer_id: int):
        async with session(engine) as db:
            row = (await db.execute(select(vc).where(vc.c.id == customer_id))).first()
        if row is None:
            return _err(404, "customer not found")
        return _customer(row)

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("MOCK_VERIFY_HOST", "0.0.0.0"),
                port=int(os.environ.get("MOCK_VERIFY_PORT", "8082")))
