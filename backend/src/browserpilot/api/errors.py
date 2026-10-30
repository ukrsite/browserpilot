# ruff: noqa: E501
"""Error envelope (API contracts 1.1): {"error": {"code", "message", "reason_code", "details", "request_id"}}."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

STATUS_CODES = {
    404: ("NOT_FOUND", "Not found."),
    405: ("METHOD_NOT_ALLOWED", "Method not allowed."),
}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        reason_code: str | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.reason_code = reason_code
        self.details = details or {}
        self.headers = headers or {}


def envelope(
    status: int,
    code: str,
    message: str,
    *,
    request_id: str | None = None,
    reason_code: str | None = None,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = {
        "error": {
            "code": code,
            "message": message,
            "reason_code": reason_code,
            "details": details or {},
            "request_id": request_id,
        }
    }
    return JSONResponse(body, status_code=status, headers=headers)


def _rid(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return envelope(
            exc.status,
            exc.code,
            exc.message,
            request_id=_rid(request),
            reason_code=exc.reason_code,
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only path/code/message: never echo the submitted value (it may be a secret).
        fields = [
            {
                "path": ".".join(str(p) for p in e["loc"][1:]),
                "code": str(e["type"]),
                "message": str(e["msg"])[:200],
            }
            for e in exc.errors()
        ]
        return envelope(
            422,
            "VALIDATION_ERROR",
            "The request is invalid.",
            request_id=_rid(request),
            details={"fields": fields[:20]},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, msg = STATUS_CODES.get(exc.status_code, ("INTERNAL_ERROR", "Request failed."))
        return envelope(exc.status_code, code, msg, request_id=_rid(request))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        return envelope(500, "INTERNAL_ERROR", "Internal error.", request_id=_rid(request))
