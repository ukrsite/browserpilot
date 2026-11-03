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

from browserpilot.db.models import Approval, TaskStep, step_state_t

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


async def page_after(
    conn: AsyncConnection, task_id: uuid.UUID, *, after_seq: int, limit: int
) -> list[dict[str, Any]]:
    """Gap-free forward page for the UI poller (API 4.5), joined with the step's approval if any."""
    r = await conn.execute(
        sa.select(
            *_COLS,
            Approval.id.label("appr_id"),
            Approval.status.label("appr_status"),
            Approval.action_payload_hash.label("appr_hash"),
        )
        .outerjoin(Approval, Approval.step_id == TaskStep.id)
        .where(TaskStep.task_id == task_id, TaskStep.seq > after_seq)
        .order_by(TaskStep.seq.asc())
        .limit(min(max(limit, 1), 201))
    )
    out: list[dict[str, Any]] = []
    for m in r.mappings():
        d = dict(m)
        aid = d.pop("appr_id")
        d["approval"] = (
            None if aid is None else {"id": aid, "status": d.pop("appr_status"), "payload_hash": d.pop("appr_hash")}
        )
        if aid is None:
            d.pop("appr_status", None)
            d.pop("appr_hash", None)
        out.append(d)
    return out


async def close_dispatched(conn: AsyncConnection, task_id: uuid.UUID) -> int:
    """Janitor rule (plan S7b): every ``dispatched`` step of a dead run is closed — a SENSITIVE step to
    ``outcome_unknown`` (its effect may exist in the target app), a non-sensitive one to ``failed``.
    Returns the number of closed rows."""
    return (
        await conn.execute(
            sa.update(TaskStep)
            .where(TaskStep.task_id == task_id, TaskStep.state == "dispatched")
            .values(
                state=sa.case(
                    (TaskStep.policy_class == "sensitive", sa.cast(sa.literal("outcome_unknown"), step_state_t)),
                    else_=sa.cast(sa.literal("failed"), step_state_t),
                ),
                finished_at=sa.func.now(),
            )
        )
    ).rowcount


async def max_seq(conn: AsyncConnection, task_id: uuid.UUID) -> int:
    r = await conn.execute(
        sa.select(sa.func.coalesce(sa.func.max(TaskStep.seq), 0)).where(TaskStep.task_id == task_id)
    )
    return int(r.scalar_one())


async def open_steps(conn: AsyncConnection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS).where(
            TaskStep.task_id == task_id,
            TaskStep.state.in_(("awaiting_approval", "approved", "dispatched")),
        )
    )
    return [dict(x) for x in r.mappings()]
