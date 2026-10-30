# ruff: noqa: E501
"""model_calls repository (DB schema 3.6).

Role: bp_orch (SELECT, INSERT; UPDATE only of the redacted payload columns by the retention job). The CHECK
`mc_step_for_actions` encodes the step_id rule: an extraction call never has a step; a next_action call has exactly
one step iff outcome = 'step'. Payload columns must already be redacted.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import ModelCall


async def insert_call(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID | None,
    outcome: str,
    purpose: str,
    provider: str,
    model: str,
    prompt_template_version: str,
    temperature: float,
    attempts: int,
    request_sha256: str,
    model_version: str | None = None,
    latency_ms: int | None = None,
    usage: dict[str, Any] | None = None,
    error_class: str | None = None,
    response_sha256: str | None = None,
    request_redacted: Any | None = None,
    response_redacted: Any | None = None,
) -> uuid.UUID:
    r = await conn.execute(
        sa.insert(ModelCall)
        .values(
            task_id=task_id,
            step_id=step_id,
            outcome=outcome,
            purpose=purpose,
            provider=provider,
            model=model,
            model_version=model_version,
            prompt_template_version=prompt_template_version,
            temperature=temperature,
            attempts=attempts,
            latency_ms=latency_ms,
            usage=usage,
            error_class=error_class,
            request_sha256=request_sha256,
            response_sha256=response_sha256,
            request_redacted=request_redacted,
            response_redacted=response_redacted,
        )
        .returning(ModelCall.id)
    )
    return r.scalar_one()


async def count_for_task(conn: AsyncConnection, task_id: uuid.UUID) -> int:
    return int(
        (
            await conn.execute(
                sa.select(sa.func.count())
                .select_from(ModelCall)
                .where(ModelCall.task_id == task_id)
            )
        ).scalar_one()
    )
