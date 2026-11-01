# ruff: noqa: E501
"""tasks repository (DB schema 3.3).

Roles
- bp_api: `insert_task` (fresh PENDING row only: tasks_insert_guard), `get`, `list_tasks`, `cancel` (UPDATE (status) to
  CANCELLED only: tasks_guard), `find_by_idempotency_key`.
- bp_orch: every `orch_*` function (column-limited UPDATE, see the GRANT in migration 0003). The orchestrator can never
  cancel, never move AWAITING_APPROVAL -> RUNNING, never write APPROVAL_REJECTED/EXPIRED, and never complete verification.
- bp_verifier: does NOT use this module (see repos/verification.py, which reads a column-limited projection).

`tasks_guard` stamps started_at, verifying_started_at and finished_at; no caller sets them.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import Task

_COLS = list(Task.__table__.columns)


def _m(row) -> dict[str, Any] | None:  # noqa: ANN001
    return None if row is None else dict(row)


# ------------------------------------------------------------------ bp_api


async def insert_task(
    conn: AsyncConnection,
    *,
    instruction: str,
    target_profile: str,
    limits: dict[str, int],
    created_by: uuid.UUID,
    idempotency_key: str | None = None,
    idempotency_request_hash: str | None = None,
) -> uuid.UUID:
    r = await conn.execute(
        sa.insert(Task)
        .values(
            instruction=instruction,
            target_profile=target_profile,
            limits=limits,
            created_by=created_by,
            idempotency_key=idempotency_key,
            idempotency_request_hash=idempotency_request_hash,
        )
        .returning(Task.id)
    )
    return r.scalar_one()


async def get(conn: AsyncConnection, task_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*_COLS).where(Task.id == task_id))
    return _m(r.mappings().first())


async def find_by_idempotency_key(
    conn: AsyncConnection, created_by: uuid.UUID, key: str
) -> dict[str, Any] | None:
    r = await conn.execute(
        sa.select(*_COLS).where(Task.created_by == created_by, Task.idempotency_key == key)
    )
    return _m(r.mappings().first())


async def list_tasks(
    conn: AsyncConnection,
    *,
    statuses: list[str] | None = None,
    profile: str | None = None,
    created_by: uuid.UUID | None = None,
    partially_completed: bool | None = None,
    needs_operator_review: bool | None = None,
    key: tuple[object, uuid.UUID] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Keyset page (API 4.2): newest first on (created_at, id); ``key`` is the exclusive upper bound."""
    q = sa.select(*_COLS)
    if statuses:
        q = q.where(Task.status.in_(statuses))
    if profile is not None:
        q = q.where(Task.target_profile == profile)
    if created_by is not None:
        q = q.where(Task.created_by == created_by)
    if partially_completed is not None:
        has_records = sa.func.coalesce(sa.func.jsonb_array_length(Task.created_records), 0) > 0
        cond = sa.and_(Task.status != "SUCCEEDED", has_records)
        q = q.where(cond if partially_completed else sa.not_(cond))
    if needs_operator_review is not None:
        q = q.where(Task.needs_operator_review.is_(needs_operator_review))
    if key is not None:
        q = q.where(sa.tuple_(Task.created_at, Task.id) < sa.tuple_(key[0], key[1]))
    q = q.order_by(Task.created_at.desc(), Task.id.desc()).limit(min(max(limit, 1), 201))
    return [dict(x) for x in (await conn.execute(q)).mappings()]


async def queue_position(conn: AsyncConnection, task_id: uuid.UUID) -> int | None:
    r = await conn.execute(
        sa.text(
            "SELECT 1 + count(*) FROM tasks o, tasks t WHERE t.id = :id AND t.status = 'PENDING' "
            "AND o.status = 'PENDING' AND o.target_profile = t.target_profile "
            "AND (o.created_at, o.id) < (t.created_at, t.id)"
        ),
        {"id": task_id},
    )
    return r.scalar_one()


async def cancel(conn: AsyncConnection, task_id: uuid.UUID) -> str | None:
    """Move a non-terminal task to CANCELLED. Returns the previous status, or None when nothing changed.

    The previous status is read under a row lock so cancel serialises against the orchestrator's fencing UPDATE.
    Pending approvals are cancelled by the caller in the same transaction (repos.approvals.cancel_pending).
    """
    prev = (
        await conn.execute(
            sa.select(Task.status)
            .where(
                Task.id == task_id,
                Task.status.in_(("PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING")),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if prev is None:
        return None
    await conn.execute(sa.update(Task).where(Task.id == task_id).values(status="CANCELLED"))
    return str(prev)


# ------------------------------------------------------------------ bp_orch

_ORCH_COLUMNS = {
    "status",
    "failure_reason",
    "failure_detail",
    "params",
    "params_schema_version",
    "needs_operator_review",
    "needs_review_reason",
    "created_records",
    "plan_state",
    "approval_wait_seconds",
    "step_count",
    "consecutive_failures",
    "relogin_used",
    "finish_outcome",
    "summary_display",
    "metrics",
    "lease_owner",
    "lease_expires_at",
    "intake_lease_owner",
    "intake_lease_expires_at",
    "intake_attempts",
    "intake_last_error",
    "verification_overdue_at",
}


async def orch_update(
    conn: AsyncConnection, task_id: uuid.UUID, *, expect_status: str | None = None, **values: Any
) -> bool:
    """Column-limited UPDATE of the orchestrator's columns, optionally guarded by the expected current status."""
    bad = set(values) - _ORCH_COLUMNS
    if bad:
        raise ValueError(f"columns not writable by the orchestrator: {sorted(bad)}")
    stmt = sa.update(Task).where(Task.id == task_id).values(**values)
    if expect_status is not None:
        stmt = stmt.where(Task.status == expect_status)
    return (await conn.execute(stmt)).rowcount == 1


async def orch_finish_completed(
    conn: AsyncConnection, task_id: uuid.UUID, summary: str | None = None
) -> bool:
    """RUNNING -> VERIFYING with finish_outcome='completed' in the SAME UPDATE (CHECK tasks_verify_needs_completed)."""
    return await orch_update(
        conn,
        task_id,
        expect_status="RUNNING",
        status="VERIFYING",
        finish_outcome="completed",
        summary_display=summary,
    )


async def orch_to_awaiting_approval(conn: AsyncConnection, task_id: uuid.UUID) -> bool:
    """RUNNING -> AWAITING_APPROVAL; the approvals row must already exist (approvals_insert_guard needs RUNNING)."""
    return await orch_update(conn, task_id, expect_status="RUNNING", status="AWAITING_APPROVAL")


async def orch_fail(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    reason: str,
    detail: str | None = None,
    *,
    from_status: str,
    needs_review: str | None = None,
) -> bool:
    values: dict[str, Any] = {
        "status": "FAILED",
        "failure_reason": reason,
        "failure_detail": detail,
    }
    if needs_review is not None:
        values.update(needs_operator_review=True, needs_review_reason=needs_review[:500])
    return await orch_update(conn, task_id, expect_status=from_status, **values)


async def orch_get_status(conn: AsyncConnection, task_id: uuid.UUID) -> str | None:
    return (
        await conn.execute(sa.select(Task.status).where(Task.id == task_id))
    ).scalar_one_or_none()


async def orch_set_plan_state(
    conn: AsyncConnection, task_id: uuid.UUID, key: str, value: dict[str, Any]
) -> bool:
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET plan_state = plan_state || jsonb_build_object(CAST(:k AS text), CAST(:v AS jsonb)) WHERE id = :id"
        ),
        {"k": key, "v": json.dumps(value), "id": task_id},
    )
    return r.rowcount == 1


async def orch_append_created_record(
    conn: AsyncConnection, task_id: uuid.UUID, record: dict[str, Any]
) -> bool:
    """Append to the created_records display mirror; frozen by tasks_guard once verification started."""
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET created_records = created_records || jsonb_build_array(CAST(:r AS jsonb)) WHERE id = :id"
        ),
        {"r": json.dumps(record), "id": task_id},
    )
    return r.rowcount == 1


async def orch_run_expired_leases(conn: AsyncConnection) -> list[uuid.UUID]:
    """Tasks RUNNING/AWAITING_APPROVAL whose run lease expired (restart/janitor recovery; nothing is resumed)."""
    r = await conn.execute(
        sa.text(
            "SELECT id FROM tasks WHERE status IN ('RUNNING','AWAITING_APPROVAL') AND lease_expires_at < now() ORDER BY created_at, id"
        )
    )
    return [x for (x,) in r.all()]
