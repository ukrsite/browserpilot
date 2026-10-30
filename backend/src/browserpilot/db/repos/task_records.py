# ruff: noqa: E501
"""task_records repository (DB schema 3.6a): worker-observed record creations, the verifier's only record ids.

Roles: bp_orch INSERT (and SELECT); bp_verifier SELECT only; bp_api SELECT. The row is written in the RESULT
transaction together with the executed step result, the created_records mirror and the action.executed audit event.
`dispatched_at` is the dispatch commit time of the creating step (taken from the step, DB clock).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import TaskRecord

_COLS = list(TaskRecord.__table__.columns)


async def insert_record(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID,
    kind: str,
    record_id: str,
    dispatched_at: datetime,
) -> uuid.UUID:
    r = await conn.execute(
        sa.insert(TaskRecord)
        .values(
            task_id=task_id,
            step_id=step_id,
            kind=kind,
            record_id=record_id,
            dispatched_at=dispatched_at,
        )
        .returning(TaskRecord.id)
    )
    return r.scalar_one()


async def list_for_task(conn: AsyncConnection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    r = await conn.execute(
        sa.select(*_COLS).where(TaskRecord.task_id == task_id).order_by(TaskRecord.observed_at)
    )
    return [dict(x) for x in r.mappings()]
