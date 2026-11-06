# ruff: noqa: E501
"""approvals repository (DB schema 3.7).

Roles
- bp_api: `list_pending`, `get`, `decide` (EXECUTE approval_decide: the only way an approval is decided; the live
  operator session is re-validated inside the database), `cancel_pending`.
- bp_orch: `insert_pending` (born pending, task must be RUNNING), `get_for_step`, `consume` (UPDATE (consumed_at) only),
  sweeper helpers `due_expired` + `expire_one` (EXECUTE approval_expire; expire_due composes them), `cancel_pending`.
No role can UPDATE approvals.status / decided_by / decided_at directly.

Ordering contract G-26 (hard invariant for every caller, asserted by TC-25.*): the approval INSERT
(`insert_pending`, task must be RUNNING) must precede the task status UPDATE to AWAITING_APPROVAL *inside the
same transaction*. The reverse order leaves a window where the task sits in AWAITING_APPROVAL with no pending
approval row; ``tasks_guard`` rejects that transition, so a caller that orders writes the wrong way gets
``23514`` instead of a corrupt state - never do it, and never split the two statements across transactions.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import Approval

_COLS = list(Approval.__table__.columns)

DECISIONS = ("approve", "reject")


async def insert_pending(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID,
    kind: str,
    action_payload_hash: str,
    summary: str,
    payload: dict[str, Any],
    timeout_seconds: int,
) -> tuple[uuid.UUID, datetime]:
    """Insert the pending approval BEFORE moving the task to AWAITING_APPROVAL (approvals_insert_guard needs RUNNING).

    `expires_at` is computed by the database clock from the task's own limits.approval_timeout_seconds (passed in).
    """
    r = await conn.execute(
        sa.insert(Approval)
        .values(
            task_id=task_id,
            step_id=step_id,
            kind=kind,
            action_payload_hash=action_payload_hash,
            summary=summary[:1000],
            payload=payload,
            expires_at=sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, 0, timeout_seconds),
        )
        .returning(Approval.id, Approval.expires_at)
    )
    row = r.one()
    return row[0], row[1]


async def get(conn: AsyncConnection, approval_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*_COLS).where(Approval.id == approval_id))
    row = r.mappings().first()
    return None if row is None else dict(row)


async def get_for_step(conn: AsyncConnection, step_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*_COLS).where(Approval.step_id == step_id))
    row = r.mappings().first()
    return None if row is None else dict(row)


async def get_pending_for_task(conn: AsyncConnection, task_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(
        sa.select(*_COLS).where(Approval.task_id == task_id, Approval.status == "pending")
    )
    row = r.mappings().first()
    return None if row is None else dict(row)


async def list_pending(conn: AsyncConnection, limit: int = 100) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS)
        .where(Approval.status == "pending")
        .order_by(Approval.requested_at.desc())
        .limit(min(max(limit, 1), 200))
    )
    return [dict(x) for x in r.mappings()]


async def list_approvals(
    conn: AsyncConnection,
    *,
    statuses: list[str] | None = None,
    task_id: uuid.UUID | None = None,
    cursor: tuple[int, datetime, uuid.UUID] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Two-section keyset page (API 4.3): pending first, oldest-first on (requested_at, id); then decided,
    newest-first on (coalesce(decided_at, requested_at), id). ``cursor`` is ``(section, key, id)`` where
    ``section`` is 0 for pending and 1 for decided; it is the exclusive position marker."""
    q = sa.select(*_COLS)
    if statuses:
        q = q.where(Approval.status.in_(statuses))
    if task_id is not None:
        q = q.where(Approval.task_id == task_id)
    pend = sa.case((Approval.status == "pending", 0), else_=1)
    pasc = sa.case((Approval.status == "pending", Approval.requested_at))
    pasc_id = sa.case((Approval.status == "pending", Approval.id))
    pdesc = sa.case(
        (Approval.status == "pending", None),
        else_=sa.func.coalesce(Approval.decided_at, Approval.requested_at),
    )
    pdesc_id = sa.case((Approval.status == "pending", None), else_=Approval.id)
    if cursor is not None:
        section, k, cid = cursor
        if section == 0:
            q = q.where(sa.or_(pend == 1, sa.tuple_(Approval.requested_at, Approval.id) > sa.tuple_(k, cid)))
        else:
            q = q.where(sa.and_(pend == 1, sa.tuple_(pdesc, Approval.id) < sa.tuple_(k, cid)))
    q = (
        q.order_by(
            pend.asc(),
            pasc.asc().nulls_last(),
            pasc_id.asc().nulls_last(),
            pdesc.desc().nulls_last(),
            pdesc_id.desc().nulls_last(),
        )
        .limit(min(max(limit, 1), 201))
    )
    return [dict(x) for x in (await conn.execute(q)).mappings()]


_DECIDE = sa.text("SELECT approval_decide(:tok, :csrf, :appr, :dec, :h, :reason)").bindparams(
    sa.bindparam("tok", type_=pg.BYTEA),
    sa.bindparam("csrf", type_=pg.BYTEA),
    sa.bindparam("appr", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("dec", type_=sa.Text),
    sa.bindparam("h", type_=sa.Text),
    sa.bindparam("reason", type_=sa.Text),
)


async def decide(
    conn: AsyncConnection,
    *,
    session_token_hash: bytes,
    csrf_hash: bytes,
    approval_id: uuid.UUID,
    decision: str,
    payload_hash: str,
    reason: str | None = None,
) -> str:
    """Call approval_decide. Returns approved | rejected | already_decided | expired | cancelled | hash_mismatch |
    not_awaiting | not_found | unauthenticated | forbidden. `decided_by` is derived from the session in the database."""
    if decision not in DECISIONS:
        raise ValueError("decision must be 'approve' or 'reject'")
    r = await conn.execute(
        _DECIDE,
        {
            "tok": session_token_hash,
            "csrf": csrf_hash,
            "appr": approval_id,
            "dec": decision,
            "h": payload_hash,
            "reason": reason,
        },
    )
    return str(r.scalar_one())


async def consume(conn: AsyncConnection, approval_id: uuid.UUID, payload_hash: str) -> bool:
    """Dispatch transaction (after the fencing UPDATE): single-use consumption. Zero rows: nothing executes."""
    r = await conn.execute(
        sa.text(
            "UPDATE approvals SET consumed_at = now() "
            "WHERE id = :id AND status = 'approved' AND consumed_at IS NULL AND action_payload_hash = :h RETURNING id"
        ),
        {"id": approval_id, "h": payload_hash},
    )
    return r.first() is not None


_EXPIRE = sa.text("SELECT approval_expire(:id)").bindparams(
    sa.bindparam("id", type_=pg.UUID(as_uuid=True))
)


async def due_expired(conn: AsyncConnection) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """``(approval_id, task_id)`` of every pending approval past ``expires_at``, oldest first."""
    rows = (
        await conn.execute(
            sa.select(Approval.id, Approval.task_id)
            .where(Approval.status == "pending", Approval.expires_at < sa.func.now())
            .order_by(Approval.expires_at)
        )
    ).all()
    return [(r[0], r[1]) for r in rows]


async def expire_one(conn: AsyncConnection, approval_id: uuid.UUID) -> bool:
    """Run ``approval_expire`` for one approval in the CALLER's transaction (it expires the row, fails the
    task APPROVAL_EXPIRED and writes its own audit events; if the audit write fails it raises and the
    caller's transaction rolls back — fail closed)."""
    res = await conn.execute(_EXPIRE, {"id": approval_id})
    return bool(res.scalar_one())


async def expire_due(conn: AsyncConnection) -> int:
    """Sweeper: expire every pending approval past expires_at (each via approval_expire, which fails its task)."""
    n = 0
    for aid, _task in await due_expired(conn):
        n += 1 if await expire_one(conn, aid) else 0
    return n


async def cancel_pending(conn: AsyncConnection, task_id: uuid.UUID, why: str) -> int:
    """Call after the task was moved to CANCELLED (why='task_cancelled') or FAILED ('task_failed'), task row locked."""
    r = await conn.execute(
        sa.text("SELECT approval_cancel_pending(:t, :w)").bindparams(
            sa.bindparam("t", type_=pg.UUID(as_uuid=True))
        ),
        {"t": task_id, "w": why},
    )
    return int(r.scalar_one())
