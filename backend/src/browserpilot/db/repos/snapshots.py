# ruff: noqa: E501
"""Retention purge (FR-6, DB schema 3.1): expired snapshots and old redacted model payloads.

Runs as bp_orch (SELECT/INSERT/DELETE on snapshots; UPDATE of the payload columns on model_calls). Everything
happens in the caller's transaction: the ``snapshot.purged`` audit event commits with the deletes, and a failed
audit write rolls the whole purge back (TC-D.21) - the trail never lags the data. ``task_steps.snapshot_id``
dangling rows are impossible: the FK is ON DELETE SET NULL and ``snapshot_sha256`` stays as the durable proof.
Never touches tasks, verification reports or the audit trail.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.db import audit
from browserpilot.db.models import ModelCall, Snapshot


async def store(conn: AsyncConnection, task_id: uuid.UUID, snap: SanitizedSnapshot) -> uuid.UUID:
    """Persist one sanitized snapshot (DB schema 3.4) and return its id (FR-41 reference target).

    The agent loop calls this inside the step-recording transaction for execution results, and in its
    own transaction for the bare ``/snapshot`` reads. ``bp_orch`` holds INSERT but no UPDATE on the
    table, so a re-delivery of the same ``(task_id, snapshot_seq)`` is a DO NOTHING plus a re-select,
    never a content rewrite. The stored ``content`` is the exact masked document the worker sent;
    ``content_sha256`` is the hash of its canonical dump (what ``task_steps.snapshot_sha256`` and the
    retention purge identify rows by after the content is gone).
    """
    stmt = (
        pg_insert(Snapshot)
        .values(
            task_id=task_id,
            snapshot_seq=snap.snapshot_seq,
            page_path=snap.page.path,
            content=snap.model_dump(mode="json"),
            content_sha256=hashlib.sha256(snap.model_dump_json().encode()).hexdigest(),
            element_count=len(snap.nodes),
            truncated=snap.truncated,
            redaction_count=snap.redactions.count,
        )
        .on_conflict_do_nothing(index_elements=["task_id", "snapshot_seq"])
        .returning(Snapshot.id)
    )
    sid = (await conn.execute(stmt)).scalar()
    if sid is None:
        r = await conn.execute(
            sa.select(Snapshot.id).where(Snapshot.task_id == task_id, Snapshot.snapshot_seq == snap.snapshot_seq)
        )
        sid = r.scalar_one()
    return uuid.UUID(str(sid))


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


async def purge_expired(
    conn: AsyncConnection, *, retention_days: int, boundary: datetime | None = None
) -> dict[str, Any]:
    """Delete expired snapshots and null redacted payloads of model calls older than ``retention_days``.

    Returns the counters written into the ``snapshot.purged`` audit event. ``boundary`` is the 03:00 UTC
    daily boundary this run services; it rides in the payload so the per-day gate (recovery.retention_tick)
    can key on the TRAIL itself without touching the chain-hashed ``created_at``. ``None`` derives it from
    the database clock.
    """
    if boundary is None:
        boundary = (
            await conn.execute(
                sa.text(
                    "SELECT (CASE WHEN now() >= b THEN b ELSE b - interval '1 day' END)"
                    " FROM (SELECT date_trunc('day', now()) + interval '3 hours' AS b) s"
                )
            )
        ).scalar_one()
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
            "boundary": boundary.astimezone(UTC).isoformat(),
            "snapshots_deleted": deleted,
            "model_payloads_nulled": nulled,
        },
    )
    return {"snapshots_deleted": deleted, "model_payloads_nulled": nulled}
