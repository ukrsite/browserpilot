# ruff: noqa: E501
"""GET /api/providers (API contract 6.4): read-only projection of the orchestrator's status row.

No configuration endpoint exists (FR-8): provider choice is deployment-owned, never operator-API-owned.
Nothing here may echo a URL or a secret: `base_url_host` has no column to read from, so it is always None.
"""

from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.api.deps import Engine, Session

router = APIRouter(prefix="/api/providers")

_SUPPORTED = ["anthropic", "openai_compatible", "scripted"]
_MODE_MAP = {"tool_use": "tools", "json_schema": "json_schema"}
_STALE_SECONDS = 30.0


@router.get("")
async def get_providers(_sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        row = await _orch_row(conn)
        age = await _orch_age(conn)
    stale = age is not None and age > _STALE_SECONDS
    problems = list((row or {}).get("problems") or [])
    if stale:
        problems.append("orchestrator_status_stale")
    return {
        "active": {
            "provider": (row or {}).get("provider"),
            "model": (row or {}).get("model"),
            "structured_mode": _MODE_MAP.get(str((row or {}).get("structured_mode")), "n/a"),
            "base_url_host": None,
            "temperature": 0,
            "prompt_template_version": "v1",
            "action_schema_version": "1",
            "key_configured": bool((row or {}).get("key_configured")),
        },
        "supported": _SUPPORTED,
        "ready": not problems,
        "problems": problems,
    }


async def _orch_row(conn: AsyncConnection) -> dict[str, object] | None:
    r = await conn.execute(sa.text("SELECT provider, model, structured_mode, key_configured, problems FROM orchestrator_status WHERE id = 1"))
    row = r.mappings().first()
    return dict(row) if row is not None else None


async def _orch_age(conn: AsyncConnection) -> float | None:
    v = (
        await conn.execute(
            sa.text("SELECT EXTRACT(EPOCH FROM (now() - beat_at)) FROM orchestrator_status WHERE id = 1")
        )
    ).scalar()
    return None if v is None else float(v)
