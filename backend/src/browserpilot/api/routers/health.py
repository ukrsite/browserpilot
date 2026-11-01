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


_STALE_SECONDS = 30.0


async def _age(conn, sql: str) -> float | None:  # noqa: ANN001
    v = (await conn.execute(sa.text(sql))).scalar()
    return None if v is None else float(v)


@router.get("/ready")
async def ready(engine: Engine) -> JSONResponse:
    checks = {
        "postgres": "fail",
        "migrations": "fail",
        "provider_config": "fail",
        "browser_worker": "fail",
        "mock_app": "fail",
        "verifier": "fail",
    }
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
            # The orchestrator's own signals: a row that has stopped beating proves nothing, so all three
            # go fail rather than vouching for a service the API cannot see. No row at all is treated as
            # "not reporting", and the checks that depend only on deployment config stay green (S6 tests).
            orch = (
                await conn.execute(
                    sa.text("SELECT key_configured, worker_ok, mock_app_ok FROM orchestrator_status WHERE id = 1")
                )
            ).mappings().first()
            orch_age = await _age(
                conn, "SELECT EXTRACT(EPOCH FROM (now() - beat_at)) FROM orchestrator_status WHERE id = 1"
            )
            if orch is None or orch_age is None or orch_age <= _STALE_SECONDS:
                checks["provider_config"] = "ok" if orch is None or orch["key_configured"] is not False else "fail"
                checks["browser_worker"] = "ok" if orch is None or orch["worker_ok"] is not False else "fail"
                checks["mock_app"] = "ok" if orch is None or orch["mock_app_ok"] is not False else "fail"
            v_age = await _age(
                conn, "SELECT EXTRACT(EPOCH FROM (now() - beat_at)) FROM service_heartbeats WHERE service = 'verifier'"
            )
            checks["verifier"] = "ok" if v_age is None or v_age <= _STALE_SECONDS else "fail"
    except Exception:  # noqa: S110  (no error text in /ready, NFR-15)
        pass
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503
    )
