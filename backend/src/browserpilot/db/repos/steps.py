# ruff: noqa: E501
"""task_steps repository (DB schema 3.5).

Role: bp_orch (SELECT, INSERT, UPDATE). bp_api and bp_verifier read steps only through the audit trail and
approvals payload; bp_api has SELECT.

`proposed_action` and `execution_result` must already be redacted by the caller (architecture 9.3).
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import TaskStep

_COLS = list(TaskStep.__table__.columns)


async def next_seq(conn: AsyncConnection, task_id: uuid.UUID) -> int:
    r = await conn.execute(
        sa.select(sa.func.coalesce(sa.func.max(TaskStep.seq), 0) + 1).where(
            TaskStep.task_id == task_id
        )
    )
    return int(r.scalar_one())


async def insert_step(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID,
    seq: int,
    action_type: str,
    action_schema_version: str,
    proposed_action: dict[str, Any],
    validation_result: str,
    validation_errors: Any | None = None,
    policy_class: str | None = None,
    rationale: str | None = None,
    resolved_target: dict[str, Any] | None = None,
) -> tuple[uuid.UUID, str]:
    """Insert a proposed step; an invalid proposal is born in state 'invalid' (CHECK steps_invalid_iff_state)."""
    state = "invalid" if validation_result == "invalid" else "proposed"
    r = await conn.execute(
        sa.insert(TaskStep)
        .values(
            task_id=task_id,
            seq=seq,
            action_type=action_type,
            action_schema_version=action_schema_version,
            proposed_action=proposed_action,
            validation_result=validation_result,
            validation_errors=validation_errors,
            policy_class=policy_class,
            state=state,
            rationale=rationale[:300] if rationale else None,
            resolved_target=resolved_target,
        )
        .returning(TaskStep.id, TaskStep.state)
    )
    row = r.one()
    return row[0], row[1]


async def get(conn: AsyncConnection, step_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*_COLS).where(TaskStep.id == step_id))
    row = r.mappings().first()
    return None if row is None else dict(row)


async def list_for_task(conn: AsyncConnection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS).where(TaskStep.task_id == task_id).order_by(TaskStep.seq)
    )
    return [dict(x) for x in r.mappings()]


async def set_state(
    conn: AsyncConnection,
    step_id: uuid.UUID,
    state: str,
    *,
    expect: tuple[str, ...] | None = None,
    **values: Any,
) -> bool:
    """Move a step to `state` (optionally only from `expect`), stamping started_at/finished_at from the DB clock."""
    extra: dict[str, Any] = dict(values)
    if state == "dispatched":
        extra["started_at"] = sa.func.now()
    if state in ("succeeded", "failed", "outcome_unknown"):
        extra["finished_at"] = sa.func.now()
    stmt = sa.update(TaskStep).where(TaskStep.id == step_id).values(state=state, **extra)
    if expect:
        stmt = stmt.where(TaskStep.state.in_(expect))
    return (await conn.execute(stmt)).rowcount == 1


async def set_result(
    conn: AsyncConnection,
    step_id: uuid.UUID,
    *,
    state: str,
    execution_result: dict[str, Any],
    snapshot_id: uuid.UUID | None = None,
    snapshot_sha256: str | None = None,
) -> bool:
    return await set_state(
        conn,
        step_id,
        state,
        execution_result=execution_result,
        snapshot_id=snapshot_id,
        snapshot_sha256=snapshot_sha256,
    )


async def mark_awaiting_approval(
    conn: AsyncConnection, step_id: uuid.UUID, approval_payload_hash: str
) -> bool:
    return await set_state(
        conn,
        step_id,
        "awaiting_approval",
        expect=("proposed",),
        approval_payload_hash=approval_payload_hash,
    )


async def open_steps(conn: AsyncConnection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS).where(
            TaskStep.task_id == task_id,
            TaskStep.state.in_(("awaiting_approval", "approved", "dispatched")),
        )
    )
    return [dict(x) for x in r.mappings()]
