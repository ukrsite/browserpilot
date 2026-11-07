# ruff: noqa: E501
"""Fail-safe restart, the janitor and retention (plan S7b, architecture 5.1 / 11.3, NFR-9, FR-68, FR-6).

Nothing is ever *resumed*: an expired run lease means the instance that held it is gone, and its tasks end
``FAILED/WORKER_INTERRUPTED`` with ``needs_operator_review`` — dispatched sensitive steps to ``outcome_unknown``
(their effect may exist in the target app) and dispatched non-sensitive steps to ``failed`` (TC-12.1, TC-24.9).
The janitor additionally closes browser contexts that belong to terminal tasks, marks a ``VERIFYING`` task
overdue once when it has waited strictly longer than ``BP_ORCH_VERIFY_OVERDUE_SECONDS`` (never
auto-transitioned, ``needs_operator_review`` untouched — TC-7.16/TC-26.4/26.5) and refreshes stale ``metrics``
on terminal tasks. Retention runs daily at 03:00 UTC and at startup if that run was missed, and is audited
even when it purges nothing (TC-13.11, TC-S.13).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.contracts.reasons import FailureReason
from browserpilot.db import audit
from browserpilot.db.models import AuditEvent, Task
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import snapshots as snapshots_repo
from browserpilot.db.repos import steps as steps_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.observability.redaction import id_scope
from browserpilot.orchestrator.worker_client import WorkerClient, WorkerError

log = logging.getLogger(__name__)

# statuses the janitor may take over (a live loop owns the task otherwise)
_CUTOFF_STATUSES = ("RUNNING", "AWAITING_APPROVAL")


# ------------------------------------------------------------------ expired run leases


async def _fail_one(engine: AsyncEngine, task_id: uuid.UUID, *, trigger: str) -> bool:
    """Fail one lease-expired task in its own transaction (row-locked, so it serialises against a late
    heartbeat and against the API's cancel). True when this call moved the task."""
    async with engine.begin() as conn:
        # the guard is the locking SELECT itself: a heartbeat that landed between the id list and this lock
        # renews lease_expires_at and drops the row out of the WHERE (and the lock serialises against one
        # that is merely waiting for it).
        status = (
            await conn.execute(
                sa.select(Task.status)
                .where(
                    Task.id == task_id,
                    Task.status.in_(_CUTOFF_STATUSES),
                    Task.lease_expires_at < sa.func.now(),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if status is None:
            return False
        await steps_repo.close_dispatched(conn, task_id)
        if not await tasks_repo.orch_fail(
            conn,
            task_id,
            FailureReason.WORKER_INTERRUPTED.value,
            "The orchestrator instance that ran this task stopped.",
            from_status=status,
            needs_review="run lease expired",
        ):
            return False
        if status == "AWAITING_APPROVAL":
            await approvals_repo.cancel_pending(conn, task_id, "task_failed")
        await audit.append(
            conn,
            task_id=task_id,
            actor="system",
            event_type="task.state_changed",
            payload={
                "from": status,
                "to": "FAILED",
                "reason_code": FailureReason.WORKER_INTERRUPTED.value,
                "trigger": trigger,
            },
        )
        await audit.append(
            conn,
            task_id=task_id,
            actor="system",
            event_type="task.flagged_for_review",
            payload={"reason": "run lease expired"},
        )
        await tasks_repo.orch_write_metrics(conn, task_id)
    log.warning("lease_lost task %s failed by %s", task_id, trigger)
    return True


async def fail_expired_runs(engine: AsyncEngine, *, running: AbstractSet[uuid.UUID] = frozenset()) -> int:
    """Fail every task whose RUN lease has expired, skipping the ones this process is actively running.
    Returns how many tasks were moved."""
    async with engine.connect() as conn:
        ids = await tasks_repo.orch_run_expired_leases(conn)
    n = 0
    for task_id in ids:
        if task_id in running:
            continue
        if await _fail_one(engine, task_id, trigger="janitor"):
            n += 1
    return n


async def fail_lapsed_lease(engine: AsyncEngine, task_id: uuid.UUID) -> bool:
    """Apply the janitor's verdict to ONE task whose run lease has lapsed, from the process that owns the run.
    ``fail_expired_runs`` deliberately skips tasks this instance is running, and the lease renewal is fenced
    against resurrecting an expired lease -- so a lease that lapses while the process stays alive (a DB
    outage outlasting the TTL is the canonical shape) would otherwise never be failed at all. The same
    row-locked guard as the janitor's path makes this safe everywhere: a terminal move, a cancel, a live
    lease (even under a stolen owner -- the fence's job) or a concurrent failer wins, and this no-ops."""
    return await _fail_one(engine, task_id, trigger="heartbeat")


async def startup_recovery(engine: AsyncEngine, *, running: AbstractSet[uuid.UUID] = frozenset()) -> int:
    """At startup, fail tasks whose lease is ALREADY expired immediately (PRD v0.6 NFR-9, TC-12.1) and
    record one ``system.startup_recovery`` event on the system chain. Nothing else is reclaimed."""
    n = 0
    failed_ids: list[str] = []
    async with engine.connect() as conn:
        ids = await tasks_repo.orch_run_expired_leases(conn)
    for task_id in ids:
        if task_id in running:
            continue
        if await _fail_one(engine, task_id, trigger="startup_recovery"):
            n += 1
            failed_ids.append(str(task_id))
    async with engine.begin() as conn:
        await audit.append(
            conn,
            task_id=None,
            actor="system",
            event_type="system.startup_recovery",
            payload={"tasks_failed": n, "task_ids": failed_ids},
        )
    log.info("system.startup_recovery: %d task(s) failed at startup", n)
    return n


# ------------------------------------------------------------------ audit-broken fail-close (TC-F.3)


async def fail_close_fallback(
    engine: AsyncEngine,
    spool_dir: str,
    task_id: uuid.UUID,
    code: FailureReason,
    detail: str,
    *,
    review: str | None = None,
) -> None:
    """The fallback transaction WITHOUT audit for a task whose audited failure path could not run because
    the audit trail itself fails (NFR-8 fail closed: the task must still end terminal, never stay
    RUNNING/AWAITING behind a broken trigger). The events the lost transaction would have written are
    spooled for replay. A pending approval cannot be cancelled here (``approval_cancel_pending`` writes
    audit internally); the expiry sweeper expires it once the trigger recovers. Used by
    ``AgentRunner.fail_close`` and directly by the sweeper when scheduling is disabled (no runner)."""
    moved = False
    prev_status = ""
    try:
        async with engine.begin() as conn:
            prev_status = await tasks_repo.orch_get_status(conn, task_id) or ""
            if prev_status not in _CUTOFF_STATUSES:
                return
            moved = await tasks_repo.orch_fail(
                conn, task_id, code.value, detail, from_status=prev_status, needs_review=review
            )
            if moved:
                await tasks_repo.orch_write_metrics(conn, task_id)
    except Exception:
        log.exception("fallback fail-close of task %s failed", task_id)
        return
    if not moved:
        return
    audit.spool_event(
        spool_dir,
        task_id=task_id,
        actor="system",
        event_type="task.state_changed",
        payload={
            "from": prev_status,
            "to": "FAILED",
            "reason_code": code.value,
            "trigger": "orchestrator",
        },
    )
    if review is not None:
        audit.spool_event(
            spool_dir,
            task_id=task_id,
            actor="system",
            event_type="task.flagged_for_review",
            payload={"reason": review},
        )


# ------------------------------------------------------------------ janitor beat


async def janitor_tick(
    engine: AsyncEngine,
    worker: WorkerClient,
    *,
    running: AbstractSet[uuid.UUID] = frozenset(),
    verify_overdue_s: float = 120.0,
) -> None:
    """Every 30 s (plan S7b): expired leases, terminal-task contexts, verification-overdue marker,
    stale terminal metrics."""
    await fail_expired_runs(engine, running=running)
    await _close_terminal_contexts(engine, worker)
    await _mark_verifying_overdue(engine, threshold_s=verify_overdue_s)
    await _refresh_stale_metrics(engine)


async def _close_terminal_contexts(engine: AsyncEngine, worker: WorkerClient) -> None:
    """Close worker contexts whose task is terminal (a leak after a crash or a missed DELETE — architecture 5.1)."""
    try:
        contexts = await worker.list_contexts()
    except WorkerError:
        log.warning("janitor could not list worker contexts")
        return
    for ctx in contexts:
        try:
            task_id = uuid.UUID(ctx.task_id)
        except ValueError:
            continue
        async with engine.connect() as conn:
            status = await tasks_repo.orch_get_status(conn, task_id)
        if status in ("SUCCEEDED", "FAILED", "CANCELLED"):
            try:
                await worker.delete_context(task_id)
            except WorkerError:
                log.warning("janitor could not close context for task %s", task_id)


async def _mark_verifying_overdue(engine: AsyncEngine, *, threshold_s: float) -> None:
    async with engine.connect() as conn:
        ids = await tasks_repo.orch_verifying_overdue(conn, threshold_s=threshold_s)
    for task_id in ids:
        with id_scope(task_id=str(task_id), correlation_id=str(task_id)):
            async with engine.begin() as conn:
                if not await tasks_repo.orch_set_verification_overdue(conn, task_id):
                    continue
                await audit.append(
                    conn,
                    task_id=task_id,
                    actor="system",
                    event_type="task.verification_overdue",
                    payload={"threshold_seconds": threshold_s},
                )
            log.warning("verification_overdue")  # alert name (TC-N.16); the marker above is the fact
        # needs_operator_review is deliberately NOT set here (TC-7.16 / TC-26.4): overdue is a marker, not a verdict.


async def _refresh_stale_metrics(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        ids = await tasks_repo.orch_terminal_metrics_stale(conn)
    for task_id in ids:
        async with engine.begin() as conn:
            await tasks_repo.orch_write_metrics(conn, task_id)


# ------------------------------------------------------------------ retention


def _last_0300_utc(now: datetime) -> datetime:
    """The most recent 03:00 UTC boundary at or before ``now``."""
    boundary = now.astimezone(UTC).replace(hour=3, minute=0, second=0, microsecond=0)
    if boundary > now.astimezone(UTC):
        boundary -= timedelta(days=1)
    return boundary


async def _purged_for_boundary(engine: AsyncEngine, boundary: datetime) -> bool:
    """True when a ``snapshot.purged`` event already serviced this daily boundary (retention is idempotent
    per day through the audit trail itself, so a restarted instance never double-runs it for a day). The
    gate keys on the boundary recorded in the event PAYLOAD, not the row's ``created_at``: that column is
    chain-hashed and written by the DB clock, so it cannot move with a seam that advances the reference
    clock without touching the trail. Comparing isoformat strings keeps the JSONB predicate index-free and
    exact -- both sides are rendered from a tz-aware 03:00 UTC datetime."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                sa.select(AuditEvent.id)
                .where(
                    AuditEvent.event_type == "snapshot.purged",
                    AuditEvent.payload["boundary"].astext == boundary.astimezone(UTC).isoformat(),
                )
                .limit(1)
            )
        ).first()
    return row is not None


async def retention_tick(engine: AsyncEngine, *, retention_days: int, now: datetime | None = None) -> bool:
    """Run the retention purge if the latest 03:00 UTC boundary has no ``snapshot.purged`` event yet
    (covers the daily beat and the at-startup-if-missed rule). True when a purge ran. The purge and its
    audit live in the same transaction (TC-D.21); a failure keeps the data and raises to the loop.
    ``now`` is the boundary reference (defaults to the DB clock); the purge cutoff itself always runs
    against the database's ``now()`` — fixtures age the data, never the reference."""
    if now is None:
        async with engine.connect() as conn:
            now = (await conn.execute(sa.text("SELECT now()"))).scalar_one()
    boundary = _last_0300_utc(now)
    if await _purged_for_boundary(engine, boundary):
        return False
    try:
        async with engine.begin() as conn:
            await snapshots_repo.purge_expired(conn, retention_days=retention_days, boundary=boundary)
    except Exception:
        log.exception("retention_run_failed")
        raise
    log.info("retention ran for boundary %s", boundary.isoformat())
    return True
