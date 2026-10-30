# ruff: noqa: E501
"""GET /health and GET /ready (root level, unauthenticated, no error text)."""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from browserpilot.api.deps import Engine

router = APIRouter()


def _expected_head() -> str | None:
    """Newest revision id in backend/alembic/versions (None when the scripts are not shipped)."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        ini = Path(__file__).resolve().parents[4] / "alembic.ini"
        if not ini.exists():
            return None
        return ScriptDirectory.from_config(Config(str(ini))).get_current_head()
    except Exception:
        return None


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(engine: Engine) -> JSONResponse:
    checks = {"postgres": "fail", "migrations": "fail"}
    try:
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
            checks["postgres"] = "ok"
            current = (
                (await conn.execute(sa.text("SELECT version_num FROM alembic_version")))
                .scalars()
                .all()
            )
            head = _expected_head()
            if current and (head is None or head in current):
                checks["migrations"] = "ok"
    except Exception:  # noqa: S110  (no error text in /ready, NFR-15)
        pass
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503
    )
