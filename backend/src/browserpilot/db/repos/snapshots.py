# ruff: noqa: E501
"""Retention purge (FR-6, DB schema 3.1): expired snapshots and old redacted model payloads.

Runs as bp_orch (SELECT/INSERT/DELETE on snapshots; UPDATE of the payload columns on model_calls). Everything
happens in the caller's transaction: the ``snapshot.purged`` audit event commits with the deletes, and a failed
audit write rolls the whole purge back (TC-D.21) - the trail never lags the data. ``task_steps.snapshot_id``
dangling rows are impossible: the FK is ON DELETE SET NULL and ``snapshot_sha256`` stays as the durable proof.
Never touches tasks, verification reports or the audit trail.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db import audit
from browserpilot.db.models import ModelCall, Snapshot


async def get(conn: AsyncConnection, snapshot_id: uuid.UUID) -> dict[str, Any] | None:
    """Read one snapshot row (API 5.4, bp_api SELECT). None after the retention purge."""
    r = await conn.execute(
        sa.select(
            Snapshot.id,
            Snapshot.task_id,
            Snapshot.snapshot_seq,
            Snapshot.content,
            Snapshot.content_sha256,
            Snapshot.created_at,
            Snapshot.expires_at,
        ).where(Snapshot.id == snapshot_id)
    )
    row = r.mappings().first()
    return dict(row) if row is not None else None


async def purge_expired(conn: AsyncConnection, *, retention_days: int) -> dict[str, Any]:
    """Delete expired snapshots and null redacted payloads of model calls older than ``retention_days``.

    Returns the counters written into the ``snapshot.purged`` audit event.
    """
    cutoff = (await conn.execute(sa.text("SELECT now() - make_interval(days => :d)"), {"d": retention_days})).scalar_one()
    deleted = len(
        (await conn.execute(sa.delete(Snapshot).where(Snapshot.expires_at < sa.func.now()).returning(Snapshot.id)))
        .all()
    )
    nulled = (
        await conn.execute(
            sa.update(ModelCall)
            .where(ModelCall.created_at < cutoff, ModelCall.payloads_purged_at.is_(None))
            .values(request_redacted=None, response_redacted=None, payloads_purged_at=sa.func.now())
        )
    ).rowcount
    await audit.append(
        conn,
        task_id=None,
        actor="system",
        event_type="snapshot.purged",
        payload={
            "cutoff": cutoff.isoformat(),
            "snapshots_deleted": deleted,
            "model_payloads_nulled": nulled,
        },
    )
    return {"snapshots_deleted": deleted, "model_payloads_nulled": nulled}
