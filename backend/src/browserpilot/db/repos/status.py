# ruff: noqa: E501
"""Liveness and readiness tables (DB schema 3.1): service_heartbeats and orchestrator_status.

TC-26.7 is the boundary these repos sit inside: the verifier row of ``service_heartbeats`` is writable by
``bp_verifier`` alone, ``orchestrator_status`` by ``bp_orch`` alone - no cross-writes, so neither service can
beat for the other and ``/ready`` cannot be made green by a compromised neighbour.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import OrchestratorStatus, ServiceHeartbeat


async def heartbeat(conn: AsyncConnection, *, instance: str) -> None:
    """Verifier liveness beat (the only service with a heartbeat row; orchestrator beats in status)."""
    stmt = (
        pg.insert(ServiceHeartbeat)
        .values(service="verifier", instance=instance)
        .on_conflict_do_update(
            index_elements=[ServiceHeartbeat.service],
            set_={"beat_at": sa.func.now(), "instance": instance},
        )
    )
    await conn.execute(stmt)


async def upsert_orchestrator_status(
    conn: AsyncConnection,
    *,
    instance: str,
    provider: str | None = None,
    model: str | None = None,
    structured_mode: str | None = None,
    key_configured: bool | None = None,
    problems: list[str] | None = None,
    worker_ok: bool | None = None,
    mock_app_ok: bool | None = None,
    overwrite: bool = False,
) -> None:
    """Singleton row (id = 1). Omitted fields keep their previous value (beat-only upsert); with
    ``overwrite`` the whole snapshot is written, so a False ``key_configured`` or a now-empty
    ``problems`` list actually lands (plan S7a: every 10 s beat is a full snapshot)."""
    values: dict[str, Any] = {"id": 1, "instance": instance, "beat_at": sa.func.now()}
    full = {"provider": provider, "model": model, "structured_mode": structured_mode}
    if overwrite:
        values.update(full)
        values["key_configured"] = bool(key_configured)
        values["problems"] = list(problems or [])
        values["worker_ok"] = bool(worker_ok)
        values["mock_app_ok"] = bool(mock_app_ok)
    else:
        for field, value in full.items():
            if value is not None:
                values[field] = value
        if key_configured is not None:
            values["key_configured"] = bool(key_configured)
        if problems is not None:
            values["problems"] = problems
        if worker_ok is not None:
            values["worker_ok"] = worker_ok
        if mock_app_ok is not None:
            values["mock_app_ok"] = mock_app_ok
    set_ = dict(values)
    set_.pop("id")
    stmt = (
        pg.insert(OrchestratorStatus)
        .values(**values)
        .on_conflict_do_update(index_elements=[OrchestratorStatus.id], set_=set_)
    )
    await conn.execute(stmt)


async def get_orchestrator_status(conn: AsyncConnection) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*OrchestratorStatus.__table__.columns).where(OrchestratorStatus.id == 1))
    row = r.mappings().first()
    return dict(row) if row is not None else None


async def get_heartbeats(conn: AsyncConnection) -> dict[str, dict[str, Any]]:
    r = await conn.execute(sa.select(*ServiceHeartbeat.__table__.columns))
    return {row["service"]: dict(row) for row in r.mappings()}
