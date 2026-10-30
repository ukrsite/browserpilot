# ruff: noqa: E501
"""Audit append through the role-callable `audit_append` function (DB schema 3.9, 3.9a).

The application never writes audit_events directly (it has no privilege to). `append` must run in the SAME
transaction as the state change it records (fail closed, NFR-8): if the function raises (for example because the
event type is not allowed for the calling role), the whole transaction rolls back.

Usage by role: bp_api (user/system API events), bp_orch (orchestrator events, NULL actor user). bp_verifier cannot
call it; verification events are written inside verifier_complete.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import SYSTEM_CHAIN_ID, actor_type_t, audit_event_type_t

_APPEND = sa.text(
    "SELECT audit_append(:chain, :task, :step, :actor, :etype, :payload, :usr)"
).bindparams(
    sa.bindparam("chain", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("task", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("step", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("actor", type_=actor_type_t),
    sa.bindparam("etype", type_=audit_event_type_t),
    sa.bindparam("payload", type_=pg.JSONB),
    sa.bindparam("usr", type_=pg.UUID(as_uuid=True)),
)


async def append(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID | None,
    actor: str,
    event_type: str,
    payload: dict[str, Any],
    step_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> int:
    """Append one event. Task events use chain = task id; non-task events use the fixed system chain."""
    chain = task_id if task_id is not None else SYSTEM_CHAIN_ID
    res = await conn.execute(
        _APPEND,
        {
            "chain": chain,
            "task": task_id,
            "step": step_id,
            "actor": actor,
            "etype": event_type,
            "payload": payload,
            "usr": actor_user_id,
        },
    )
    return int(res.scalar_one())
