"""Fault catalogue and loaders shared by the UI service and the test endpoints (FR-39, AC-4).

Faults live in the `faults` table (name + jsonb params) so the UI (mock_rw) and the verify service (mock_ro, through
`verify.faults`, which exposes only `visible_after_attempt`) see the same state. Each fault is read per request:
a test enables a fault and the very next request honours it.

Parameters (all optional, all validated here):
  http_5xx              {"path_prefix": "/app/customers", "status": 500|502|503}   path-scoped server error (G-2)
  reflect_secret        {"variant": "query"|"field"|"error"}                      password reflected back (G-5)
  session_expire_after  {"requests": N}                                           session dies after N requests
  access_denied         {"path_prefix": "/app/invoices"}                          403 denied page (default: all /app/)
  visible_after_attempt {"k": N}                                                  record reads 404 until attempt N
  inject_text           {"text": "..."}                                           extra text shown on pages
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from mock_app.db import session
from mock_app.db.models import Fault

FAULT_NAMES = frozenset({
    "silent_drop_invoice", "silent_drop_job", "silent_drop_customer",
    "mfa_challenge", "captcha_challenge", "access_denied", "session_expire_after", "login_reject",
    "visible_after_attempt", "duplicate_invoice_number", "validation_error_job",
    "force_finalize_invoice", "armed_decoys", "inject_text", "http_5xx", "reflect_secret",
})

_HTTP_5XX_STATUSES = {500, 502, 503}
_REFLECT_VARIANTS = {"query", "field", "error"}


class FaultParamError(ValueError):
    """Raised for a fault whose params are malformed (reported as 422)."""


def validate(name: str, params: dict[str, Any]) -> dict[str, Any]:
    if name not in FAULT_NAMES:
        raise FaultParamError(f"unknown fault {name!r}")
    if not isinstance(params, dict):
        raise FaultParamError("params must be an object")
    if name == "http_5xx":
        status = params.get("status", 500)
        prefix = params.get("path_prefix", "/app/")
        if status not in _HTTP_5XX_STATUSES or not isinstance(prefix, str) or not prefix.startswith("/"):
            raise FaultParamError("http_5xx needs status in 500/502/503 and a path_prefix starting with /")
        return {"status": status, "path_prefix": prefix}
    if name == "reflect_secret":
        variant = params.get("variant", "query")
        if variant not in _REFLECT_VARIANTS:
            raise FaultParamError("reflect_secret variant must be query, field or error")
        return {"variant": variant}
    if name == "session_expire_after":
        n = params.get("requests", 1)
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise FaultParamError("session_expire_after needs requests >= 0")
        return {"requests": n}
    if name == "visible_after_attempt":
        k = params.get("k", 2)
        if not isinstance(k, int) or isinstance(k, bool) or k < 1:
            raise FaultParamError("visible_after_attempt needs k >= 1")
        return {"k": k}
    if name == "access_denied":
        prefix = params.get("path_prefix", "/app/")
        if not isinstance(prefix, str) or not prefix.startswith("/"):
            raise FaultParamError("access_denied path_prefix must start with /")
        return {"path_prefix": prefix}
    if name == "inject_text":
        text = params.get("text", "")
        if not isinstance(text, str) or len(text) > 500:
            raise FaultParamError("inject_text needs text up to 500 characters")
        return {"text": text}
    return {}


async def load_faults(engine: AsyncEngine) -> dict[str, dict[str, Any]]:
    async with session(engine) as db:
        rows = (await db.execute(select(Fault.name, Fault.params))).all()
    return {name: dict(params or {}) for name, params in rows}
