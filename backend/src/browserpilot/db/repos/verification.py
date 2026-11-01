# ruff: noqa: E501
"""Verifier-side and report-read repository (DB schema 3.8, 3.10, 4).

Roles
- bp_verifier: `claim_verifying` (column-limited SELECT/UPDATE of the verify lease on tasks), `get_params`,
  `record_ids` (task_records SELECT), `complete` (EXECUTE verifier_complete, the ONLY write path to SUCCEEDED/FAILED
  from VERIFYING), `beat` (service_heartbeats upsert).
- bp_api / bp_orch: `get_report` (SELECT on verification_reports).
bp_verifier has no grant on instruction, summary_display, created_records, audit_* (column-limited SELECT).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

VERIFY_LEASE_TTL_SECONDS = 30


async def claim_verifying(
    conn: AsyncConnection, instance: str, *, ttl_seconds: int = VERIFY_LEASE_TTL_SECONDS
) -> dict[str, Any] | None:
    """Claim one VERIFYING task (FOR UPDATE SKIP LOCKED + verify lease). Returns {id, target_profile, params} or None."""
    r = await conn.execute(
        sa.text(
            "UPDATE public.tasks SET verify_lease_owner = :instance, verify_lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = (SELECT id FROM public.tasks WHERE status = 'VERIFYING' "
            "            AND (verify_lease_expires_at IS NULL OR verify_lease_expires_at < now()) "
            "            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) "
            "RETURNING id, target_profile, params"
        ),
        {"instance": instance, "ttl": ttl_seconds},
    )
    row = r.mappings().first()
    return None if row is None else dict(row)


async def renew_lease(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    instance: str,
    *,
    ttl_seconds: int = VERIFY_LEASE_TTL_SECONDS,
) -> bool:
    r = await conn.execute(
        sa.text(
            "UPDATE public.tasks SET verify_lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = :id AND verify_lease_owner = :instance AND status = 'VERIFYING' RETURNING id"
        ),
        {"id": task_id, "instance": instance, "ttl": ttl_seconds},
    )
    return r.first() is not None


async def record_ids(conn: AsyncConnection, task_id: uuid.UUID) -> list[dict[str, Any]]:
    """The verifier's record ids come from task_records, never from tasks.created_records."""
    r = await conn.execute(
        sa.text(
            "SELECT kind, record_id, dispatched_at, observed_at FROM public.task_records WHERE task_id = :t ORDER BY observed_at"
        ),
        {"t": task_id},
    )
    return [dict(x) for x in r.mappings()]


_COMPLETE = sa.text(
    "SELECT public.verifier_complete(:t, CAST(:overall AS verification_overall), :safety, :checks, :ident, :started)"
).bindparams(
    sa.bindparam("t", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("overall", type_=sa.Text),
    sa.bindparam("safety", type_=sa.Boolean),
    sa.bindparam("checks", type_=pg.JSONB),
    sa.bindparam("ident", type_=sa.Text),
    sa.bindparam("started", type_=sa.DateTime(timezone=True)),
)


async def complete(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID,
    overall: str,
    safety_violation: bool,
    checks: list[dict[str, Any]],
    identity: str,
    started_at: datetime,
) -> bool:
    """Call verifier_complete. False: the task is no longer VERIFYING (cancelled or already terminal): result discarded."""
    r = await conn.execute(
        _COMPLETE,
        {
            "t": task_id,
            "overall": overall,
            "safety": safety_violation,
            "checks": checks,
            "ident": identity,
            "started": started_at,
        },
    )
    return bool(r.scalar_one())


async def beat(conn: AsyncConnection, instance: str) -> None:
    await conn.execute(
        sa.text(
            "INSERT INTO public.service_heartbeats (service, instance, beat_at) VALUES ('verifier', :i, now()) "
            "ON CONFLICT (service) DO UPDATE SET instance = EXCLUDED.instance, beat_at = now()"
        ),
        {"i": instance},
    )


async def get_report(conn: AsyncConnection, task_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(
        sa.text(
            "SELECT id, task_id, scope, overall, safety_violation, checks, verifier_identity, started_at, completed_at "
            "FROM public.verification_reports WHERE task_id = :t"
        ),
        {"t": task_id},
    )
    row = r.mappings().first()
    return None if row is None else dict(row)
