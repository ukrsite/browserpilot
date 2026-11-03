# ruff: noqa: E501
"""Orchestrator side of the approval flow (architecture 5.2, 7.4, 8, 16.2).

The orchestrator can only INSERT a fresh pending approval (before the task leaves RUNNING, so the insert guard
sees RUNNING) and set ``consumed_at`` inside the fenced dispatch transaction. It can never decide, expire a
decided approval or move AWAITING_APPROVAL back to RUNNING: ``approval_decide`` (bp_api) does all of that.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.contracts.actions import Click, RequestApproval
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.worker_rpc import DescribeSubmitResponse
from browserpilot.db import audit, queue
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import steps as steps_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.domain.approval_payload import (
    ApprovalPayload,
    PayloadField,
    PayloadProfile,
    PayloadSubmits,
    PayloadTarget,
    display_dict,
    payload_hash,
)
from browserpilot.orchestrator import redaction_sink
from browserpilot.orchestrator.worker_client import WorkerClient

TERMINAL = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})


class _Abort(Exception):
    """Raised inside a transaction block to roll it back without an error."""


def build_sensitive_payload(
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID,
    action: Click,
    desc: DescribeSubmitResponse,
    record_kind: str | None,
    page_path: str | None,
    profile: BrowserProfile,
) -> ApprovalPayload:
    """Payload from the worker's actual FormData (``describe_submit``), never from model text."""
    t = desc.target
    return ApprovalPayload(
        task_id=str(task_id),
        step_id=str(step_id),
        approval_kind="sensitive_action",
        action=action,
        target=PayloadTarget(
            ref=t.ref,
            role=t.role,
            name=t.name,
            form_id=t.form_id,
            submits=PayloadSubmits(method=t.submits.method, action_path=t.submits.action_path),
        ),
        page_path=page_path,
        fields=[
            PayloadField(
                name=f.name,
                label=f.label,
                type=f.type,
                hidden=f.hidden,
                value=f.value,
                present=f.present,
            )
            for f in desc.fields
        ],
        record_kind=record_kind if record_kind in ("customer", "job", "invoice") else "unknown",  # type: ignore[arg-type]
        profile=PayloadProfile(id=profile.id, currency_default=profile.default_currency),
    )


def build_agent_payload(
    *, task_id: uuid.UUID, step_id: uuid.UUID, action: RequestApproval, profile: BrowserProfile
) -> ApprovalPayload:
    return ApprovalPayload(
        task_id=str(task_id),
        step_id=str(step_id),
        approval_kind="agent_requested",
        action=action,
        profile=PayloadProfile(id=profile.id, currency_default=profile.default_currency),
    )


def summarize(payload: ApprovalPayload) -> str:
    if payload.approval_kind == "agent_requested" and hasattr(payload.action, "summary"):
        return str(payload.action.summary)
    name = payload.target.name if payload.target else "submit"
    return f"Approve '{name}' ({payload.record_kind}) on {payload.page_path or 'the current page'}"


async def request_approval(
    engine: AsyncEngine,
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID,
    payload: ApprovalPayload,
    timeout_seconds: int,
) -> tuple[uuid.UUID, str] | None:
    """One transaction: approval(pending) BEFORE the status UPDATE, step awaiting_approval, task
    RUNNING -> AWAITING_APPROVAL, audit. ``None``: the task is no longer RUNNING (nothing was written)."""
    digest = payload_hash(payload)
    try:
        return await _request_approval_tx(
            engine,
            task_id=task_id,
            step_id=step_id,
            payload=payload,
            digest=digest,
            timeout_seconds=timeout_seconds,
        )
    except _Abort:
        return None


async def _request_approval_tx(
    engine: AsyncEngine,
    *,
    task_id: uuid.UUID,
    step_id: uuid.UUID,
    payload: ApprovalPayload,
    digest: str,
    timeout_seconds: int,
) -> tuple[uuid.UUID, str]:
    async with engine.begin() as conn:
        approval_id, expires_at = await approvals_repo.insert_pending(
            conn,
            task_id=task_id,
            step_id=step_id,
            kind=payload.approval_kind,
            action_payload_hash=digest,
            summary=summarize(payload),
            payload=display_dict(payload),
            timeout_seconds=timeout_seconds,
        )
        await steps_repo.mark_awaiting_approval(conn, step_id, digest)
        if not await tasks_repo.orch_to_awaiting_approval(conn, task_id):
            raise _Abort
        await audit.append(
            conn,
            task_id=task_id,
            step_id=step_id,
            actor="system",
            event_type="approval.requested",
            payload={
                "approval_id": str(approval_id),
                "kind": payload.approval_kind,
                "payload_hash": digest,
                "expires_at": expires_at.isoformat(),
            },
        )
        await audit.append(
            conn,
            task_id=task_id,
            actor="system",
            event_type="task.state_changed",
            payload={
                "from": "RUNNING",
                "to": "AWAITING_APPROVAL",
                "reason_code": None,
                "trigger": "approval_requested",
            },
        )
        await redaction_sink.flush(conn, task_id=task_id, step_id=step_id)
    return approval_id, digest


class WaitResult(StrEnum):
    APPROVED = "approved"  # approval approved, task RUNNING again
    STOPPED = "stopped"  # rejected / expired / cancelled / terminal: the loop must exit


async def wait_for_decision(
    engine: AsyncEngine,
    worker: WorkerClient,
    task_id: uuid.UUID,
    approval_id: uuid.UUID,
    *,
    poll_s: float,
    keepalive_s: float,
) -> WaitResult:
    """Poll (1 s) until the decision lands or the task reaches a terminal status. A worker keep-alive is sent
    every ``keepalive_s``; the lease heartbeat runs in its own task. No state transition happens here."""
    last_keepalive = time.monotonic()
    while True:
        async with engine.connect() as conn:
            status = await tasks_repo.orch_get_status(conn, task_id)
            appr = await approvals_repo.get(conn, approval_id)
        if status is None or status in TERMINAL or status == "VERIFYING":
            return WaitResult.STOPPED
        if appr is not None:
            if appr["status"] in ("rejected", "expired", "cancelled"):
                return WaitResult.STOPPED
            if appr["status"] == "approved" and status == "RUNNING" and appr["consumed_at"] is None:
                return WaitResult.APPROVED
        if time.monotonic() - last_keepalive >= keepalive_s:
            await worker.keepalive(task_id)
            last_keepalive = time.monotonic()
        await asyncio.sleep(poll_s)


async def dispatch_fenced(
    engine: AsyncEngine,
    *,
    task_id: uuid.UUID,
    instance: str,
    step_id: uuid.UUID,
    seq: int,
    action_type: str,
    approval_id: uuid.UUID | None = None,
    approval_hash: str | None = None,
    lease_ttl_s: int = queue.LEASE_TTL_SECONDS,
) -> datetime | None:
    """The fenced dispatch transaction (B6). Returns the step's dispatch time (DB clock), or ``None`` when the
    fence did not match or the approval could not be consumed: nothing may execute. The fencing UPDATE is the
    first statement (it also takes the task row lock); a pre-execution audit failure rolls everything back."""
    try:
        return await _dispatch_tx(
            engine,
            task_id=task_id,
            instance=instance,
            step_id=step_id,
            seq=seq,
            action_type=action_type,
            approval_id=approval_id,
            approval_hash=approval_hash,
            lease_ttl_s=lease_ttl_s,
        )
    except _Abort:
        return None


async def _dispatch_tx(
    engine: AsyncEngine,
    *,
    task_id: uuid.UUID,
    instance: str,
    step_id: uuid.UUID,
    seq: int,
    action_type: str,
    approval_id: uuid.UUID | None,
    approval_hash: str | None,
    lease_ttl_s: int = queue.LEASE_TTL_SECONDS,
) -> datetime:
    async with engine.begin() as conn:
        if not await queue.fence_dispatch(conn, task_id, instance, ttl_seconds=lease_ttl_s):
            raise _Abort
        if approval_id is not None and approval_hash is not None:
            if not await approvals_repo.consume(conn, approval_id, approval_hash):
                raise _Abort
        if not await steps_repo.set_state(
            conn, step_id, "dispatched", expect=("proposed", "approved")
        ):
            raise _Abort
        await audit.append(
            conn,
            task_id=task_id,
            step_id=step_id,
            actor="system",
            event_type="action.dispatched",
            payload={
                "seq": seq,
                "action_type": action_type,
                "approval_id": str(approval_id) if approval_id else None,
            },
        )
        await redaction_sink.flush(conn, task_id=task_id, step_id=step_id)
        step = await steps_repo.get(conn, step_id)
    assert step is not None  # noqa: S101
    started: datetime = step["started_at"]
    return started
