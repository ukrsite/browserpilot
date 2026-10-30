# ruff: noqa: E501
"""Queue and lease SQL (DB schema 3.3.2), parameterised; TTLs are bind parameters, never concatenated.

All statements are the ones in the design document. There is no SKIP LOCKED on the scheduler head: skipping a
locked head would let a later task overtake it (FR-46).

Usage by role: bp_orch only (scheduler, intake, run lease, dispatch fencing). The verifier lease lives in
repos/verification.py (bp_verifier).
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

LEASE_TTL_SECONDS = 30
HEARTBEAT_SECONDS = 10
INTAKE_MAX_ATTEMPTS = 3

_UUID = pg.UUID(as_uuid=True)
_JSONB = pg.JSONB


def _is(exc: DBAPIError, *sqlstates: str) -> bool:
    return getattr(getattr(exc, "orig", None), "sqlstate", None) in sqlstates or any(
        getattr(getattr(exc.orig, "__cause__", None), "sqlstate", None) == s for s in sqlstates
    )


# ------------------------------------------------------------------ scheduler (run lease)


async def fifo_head(conn: AsyncConnection, profile: str) -> uuid.UUID | None:
    """Plain read of the FIFO head of PENDING tasks of a profile (no lock)."""
    r = await conn.execute(
        sa.text(
            "SELECT id FROM tasks WHERE status = 'PENDING' AND target_profile = :profile "
            "ORDER BY created_at, id LIMIT 1"
        ),
        {"profile": profile},
    )
    return r.scalar_one_or_none()


async def claim_head(
    conn: AsyncConnection, head: uuid.UUID, instance: str, *, ttl_seconds: int = LEASE_TTL_SECONDS
) -> bool:
    """Claim transaction: lock exactly the head with NOWAIT, then PENDING -> RUNNING with a run lease.

    Returns False for "not now": row locked (lock_not_available), params not ready (zero rows), or another task of the
    profile already active (unique_violation on tasks_one_active_per_profile). The caller rolls back and retries on the
    next tick. Run inside `engine.begin()`; a False return leaves the transaction untouched (nothing written).
    """
    try:
        async with conn.begin_nested():
            r = await conn.execute(
                sa.text(
                    "SELECT id FROM tasks WHERE id = :head AND status = 'PENDING' AND params IS NOT NULL "
                    "FOR UPDATE NOWAIT"
                ),
                {"head": head},
            )
            if r.first() is None:
                return False
            await conn.execute(
                sa.text(
                    "UPDATE tasks SET status = 'RUNNING', lease_owner = :instance, "
                    "lease_expires_at = now() + make_interval(secs => :ttl) WHERE id = :head"
                ),
                {"head": head, "instance": instance, "ttl": ttl_seconds},
            )
        return True
    except DBAPIError as exc:
        if _is(exc, "55P03", "23505"):  # lock_not_available, unique_violation
            return False
        raise


async def heartbeat_run_lease(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    instance: str,
    *,
    ttl_seconds: int = LEASE_TTL_SECONDS,
) -> bool:
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = :id AND status IN ('RUNNING','AWAITING_APPROVAL') AND lease_owner = :instance "
            "AND lease_expires_at > now() RETURNING id"
        ),
        {"id": task_id, "instance": instance, "ttl": ttl_seconds},
    )
    return r.first() is not None


async def fence_dispatch(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    instance: str,
    *,
    ttl_seconds: int = LEASE_TTL_SECONDS,
) -> bool:
    """First statement of the dispatch transaction (B6). Zero rows: cancelled/failed or lease lost: no click.

    The UPDATE takes the task row lock, so it serialises against the API's cancel UPDATE. Lock order everywhere:
    tasks row first, then approvals row.
    """
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = :task AND status = 'RUNNING' AND lease_owner = :instance AND lease_expires_at > now() "
            "RETURNING id"
        ),
        {"task": task_id, "instance": instance, "ttl": ttl_seconds},
    )
    return r.first() is not None


# ------------------------------------------------------------------ intake (param extraction lease)


async def claim_intake(
    conn: AsyncConnection, instance: str, *, ttl_seconds: int = LEASE_TTL_SECONDS
) -> uuid.UUID | None:
    """Claim the oldest PENDING task without params; a lease, never a row lock held across the model call."""
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET intake_lease_owner = :instance, "
            "intake_lease_expires_at = now() + make_interval(secs => :ttl), "
            "intake_attempts = intake_attempts + 1 "
            "WHERE id = (SELECT id FROM tasks WHERE status = 'PENDING' AND params IS NULL "
            "            AND intake_attempts < :max_attempts "
            "            AND (intake_lease_expires_at IS NULL OR intake_lease_expires_at < now()) "
            "            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED) "
            "RETURNING id"
        ),
        {"instance": instance, "ttl": ttl_seconds, "max_attempts": INTAKE_MAX_ATTEMPTS},
    )
    return r.scalar_one_or_none()


async def heartbeat_intake_lease(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    instance: str,
    *,
    ttl_seconds: int = LEASE_TTL_SECONDS,
) -> bool:
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET intake_lease_expires_at = now() + make_interval(secs => :ttl) "
            "WHERE id = :id AND intake_lease_owner = :instance RETURNING id"
        ),
        {"id": task_id, "instance": instance, "ttl": ttl_seconds},
    )
    return r.first() is not None


async def write_params_fenced(
    conn: AsyncConnection,
    task_id: uuid.UUID,
    instance: str,
    params: dict[str, Any],
    schema_version: str,
) -> bool:
    """Fenced params write: a lost lease cannot overwrite a re-claim. Returns False when the fence did not match."""
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET params = :params, params_schema_version = :v, "
            "intake_lease_owner = NULL, intake_lease_expires_at = NULL "
            "WHERE id = :id AND status = 'PENDING' AND params IS NULL "
            "AND intake_lease_owner = :instance AND intake_lease_expires_at > now() RETURNING id"
        ).bindparams(sa.bindparam("params", type_=_JSONB), sa.bindparam("id", type_=_UUID)),
        {"id": task_id, "instance": instance, "params": params, "v": schema_version},
    )
    return r.first() is not None


async def release_intake_malformed(
    conn: AsyncConnection, task_id: uuid.UUID, instance: str, attempt: int
) -> bool:
    """Malformed model output: release the lease now (the next attempt does not wait 30 s), remember why (N2)."""
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET intake_lease_owner = NULL, intake_lease_expires_at = NULL, "
            "intake_last_error = 'malformed' "
            "WHERE id = :id AND status = 'PENDING' AND params IS NULL AND intake_lease_owner = :instance "
            "AND intake_lease_expires_at > now() AND intake_attempts = :attempt RETURNING id"
        ),
        {"id": task_id, "instance": instance, "attempt": attempt},
    )
    return r.first() is not None


async def record_intake_provider_error(
    conn: AsyncConnection, task_id: uuid.UUID, instance: str, attempt: int
) -> bool:
    r = await conn.execute(
        sa.text(
            "UPDATE tasks SET intake_last_error = 'provider' "
            "WHERE id = :id AND status = 'PENDING' AND params IS NULL AND intake_lease_owner = :instance "
            "AND intake_lease_expires_at > now() AND intake_attempts = :attempt RETURNING id"
        ),
        {"id": task_id, "instance": instance, "attempt": attempt},
    )
    return r.first() is not None
