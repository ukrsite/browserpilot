# ruff: noqa: E501
"""approvals repository (DB schema 3.7).

Roles
- bp_api: `list_pending`, `get`, `decide` (EXECUTE approval_decide: the only way an approval is decided; the live
  operator session is re-validated inside the database), `cancel_pending`.
- bp_orch: `insert_pending` (born pending, task must be RUNNING), `get_for_step`, `consume` (UPDATE (consumed_at) only),
  `expire_due` (EXECUTE approval_expire), `cancel_pending`.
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


async def expire_due(conn: AsyncConnection) -> int:
    """Sweeper: expire every pending approval past expires_at (each via approval_expire, which fails its task)."""
    ids = (
        (
            await conn.execute(
                sa.text(
                    "SELECT id FROM approvals WHERE status = 'pending' AND expires_at < now() ORDER BY expires_at"
                )
            )
        )
        .scalars()
        .all()
    )
    n = 0
    for aid in ids:
        res = await conn.execute(
            sa.text("SELECT approval_expire(:id)").bindparams(
                sa.bindparam("id", type_=pg.UUID(as_uuid=True))
            ),
            {"id": aid},
        )
        n += 1 if res.scalar_one() else 0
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
