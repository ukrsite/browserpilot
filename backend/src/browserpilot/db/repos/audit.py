# ruff: noqa: E501
"""audit_events read repository (DB schema 3.9).

Roles: bp_api and bp_orch have SELECT on audit_events; nobody writes through this module (writes go through
browserpilot.db.audit.append -> audit_append, or inside the definer functions). bp_verifier has no access.
Verification of the hash chain is `bp-admin verify-audit-chain` (bp_owner, audit_verify_chain).
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import AuditEvent

_COLS = [c for c in AuditEvent.__table__.columns if c.name not in ("prev_hash",)]


async def list_for_task(
    conn: AsyncConnection, task_id: uuid.UUID, *, limit: int = 500
) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS)
        .where(AuditEvent.task_id == task_id)
        .order_by(AuditEvent.seq)
        .limit(min(max(limit, 1), 2000))
    )
    return [dict(x) for x in r.mappings()]


async def list_events(
    conn: AsyncConnection,
    *,
    event_type: str | None = None,
    actor: str | None = None,
    before_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    q = sa.select(*_COLS).order_by(AuditEvent.id.desc()).limit(min(max(limit, 1), 1000))
    if event_type:
        q = q.where(AuditEvent.event_type == event_type)
    if actor:
        q = q.where(AuditEvent.actor == actor)
    if before_id:
        q = q.where(AuditEvent.id < before_id)
    return [dict(x) for x in (await conn.execute(q)).mappings()]
