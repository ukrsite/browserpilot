# ruff: noqa: E501
"""audit_events read repository (DB schema 3.9).

Roles: bp_api and bp_orch have SELECT on audit_events; nobody writes through this module (writes go through
browserpilot.db.audit.append -> audit_append, or inside the definer functions). bp_verifier has no access.
Verification of the hash chain is `bp-admin verify-audit-chain` (bp_owner, audit_verify_chain).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import AuditEvent, User

_COLS = [c for c in AuditEvent.__table__.columns if c.name not in ("prev_hash",)]


def _view_cols() -> list[Any]:
    return [
        AuditEvent.id,
        AuditEvent.chain_id,
        AuditEvent.task_id,
        AuditEvent.step_id,
        AuditEvent.seq,
        AuditEvent.actor,
        AuditEvent.event_type,
        AuditEvent.payload,
        AuditEvent.created_at,
        sa.func.encode(AuditEvent.prev_hash, "hex").label("prev_hash"),
        sa.func.encode(AuditEvent.hash, "hex").label("hash"),
        User.id.label("au_id"),
        User.username.label("au_username"),
    ]


def _build(
    *,
    event_types: list[str] | None,
    actor: str | None,
    task_id: uuid.UUID | None,
    frm: datetime | None,
    to: datetime | None,
    after_id: int | None,
) -> Any:
    q = sa.select(*_view_cols()).outerjoin(User, User.id == AuditEvent.actor_user_id)
    if event_types:
        q = q.where(AuditEvent.event_type.in_(event_types))
    if actor is not None:
        q = q.where(AuditEvent.actor == actor)
    if task_id is not None:
        q = q.where(AuditEvent.task_id == task_id)
    if frm is not None:
        q = q.where(AuditEvent.created_at >= frm)
    if to is not None:
        q = q.where(AuditEvent.created_at <= to)
    if after_id is not None:
        q = q.where(AuditEvent.id > after_id)
    return q.order_by(
        AuditEvent.seq.asc() if task_id is not None else AuditEvent.id.asc()
    )


def _rows(res: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in res.mappings():
        d = dict(m)
        uid = d.pop("au_id")
        uname = d.pop("au_username")
        d["actor_user"] = None if uid is None else {"id": uid, "username": uname}
        out.append(d)
    return out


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
    event_types: list[str] | None = None,
    actor: str | None = None,
    task_id: uuid.UUID | None = None,
    frm: datetime | None = None,
    to: datetime | None = None,
    after_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Filtered page (API 6.1): seq ASC within one task chain, global id ASC otherwise; ``after_id`` keyset."""
    q = _build(
        event_types=event_types,
        actor=actor,
        task_id=task_id,
        frm=frm,
        to=to,
        after_id=after_id,
    ).limit(min(max(limit, 1), 100001))
    return _rows(await conn.execute(q))


async def fetch_all_events(
    conn: AsyncConnection,
    *,
    event_types: list[str] | None = None,
    actor: str | None = None,
    task_id: uuid.UUID | None = None,
    frm: datetime | None = None,
    to: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every matching event, ordered as above — export path, deliberately uncapped (API 6.2)."""
    q = _build(
        event_types=event_types,
        actor=actor,
        task_id=task_id,
        frm=frm,
        to=to,
        after_id=None,
    )
    return _rows(await conn.execute(q))
