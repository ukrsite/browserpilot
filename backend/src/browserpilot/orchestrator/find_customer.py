# ruff: noqa: E501
"""Deterministic ``find_customer`` pre-step (architecture 5.2a, FR-54, FR-64).

Never a model decision and never a ``task_steps`` row. The result lands in ``tasks.plan_state`` and a
``system.find_customer`` audit event; two or more matches fail the task ``AMBIGUOUS_CUSTOMER`` in the same
transaction. A failed RPC is not a step: the caller counts it as a consecutive failure and retries.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.contracts.params import TaskParams
from browserpilot.contracts.reasons import FailureReason
from browserpilot.contracts.worker_rpc import FindRecordsError, FindRecordsRequest
from browserpilot.db import audit
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.domain.params_rules import customer_decision, match_customers
from browserpilot.orchestrator import redaction_sink
from browserpilot.orchestrator.worker_client import WorkerClient, WorkerError


@dataclass(frozen=True)
class FindOutcome:
    """``count`` is None when the lookup itself failed (retry next iteration)."""

    count: int | None
    customer_id: str | None = None
    ambiguous: bool = False
    error: str | None = None


async def run_find_customer(
    worker: WorkerClient, engine: AsyncEngine, task_id: uuid.UUID, params: TaskParams
) -> FindOutcome:
    req = FindRecordsRequest(
        kind="customer",
        name_normalized=params.customer.name_normalized,
        email=params.customer.email,
    )
    error_class: str | None = None
    try:
        result = await worker.find_records(task_id, req)
    except WorkerError as exc:
        # transport failure of the lookup RPC (TC-3.5c/3.7): still "not a step" -- one audited failed
        # attempt the caller bounds and retries; ``worker_*`` never collides with the app_* class prefix.
        error_class = "worker_timeout" if getattr(exc, "timeout", False) else "worker_unreachable"
    else:
        redaction_sink.absorb_worker(result.redactions)
        if isinstance(result, FindRecordsError):
            error_class = result.error_class
    if error_class is not None:
        async with engine.begin() as conn:
            await audit.append(
                conn,
                task_id=task_id,
                actor="system",
                event_type="system.find_customer",
                payload={"count": None, "customer_id": None, "decision": None, "error": error_class},
            )
            await redaction_sink.flush(conn, task_id=task_id)
        return FindOutcome(None, error=error_class)

    rows: list[dict[str, Any]] = [m.model_dump() for m in result.matches]
    # defence in depth: re-apply the shared FR-54 exact match to what the worker returned
    matches = match_customers(rows, params.customer.name_normalized, params.customer.email)
    count = len(matches)
    customer_id = str(matches[0]["id"]) if count == 1 else None
    state = {"count": count, "customer_id": customer_id}
    ambiguous = customer_decision(count) == "ambiguous"

    async with engine.begin() as conn:
        await tasks_repo.orch_set_plan_state(conn, task_id, "find_customer", state)
        await audit.append(
            conn,
            task_id=task_id,
            actor="system",
            event_type="system.find_customer",
            payload={
                "count": count,
                "customer_id": customer_id,
                "decision": customer_decision(count),
            },
        )
        if ambiguous:
            # TC-3.4: the operator-visible detail must list the matching ids.
            ids = ", ".join(str(m["id"]) for m in sorted(matches, key=lambda m: int(m["id"])))
            await tasks_repo.orch_fail(
                conn,
                task_id,
                FailureReason.AMBIGUOUS_CUSTOMER.value,
                f"More than one existing customer matches the requested name (ids: {ids}).",
                from_status="RUNNING",
            )
            await audit.append(
                conn,
                task_id=task_id,
                actor="system",
                event_type="task.state_changed",
                payload={
                    "from": "RUNNING",
                    "to": "FAILED",
                    "reason_code": FailureReason.AMBIGUOUS_CUSTOMER.value,
                    "trigger": "find_customer",
                },
            )
        await redaction_sink.flush(conn, task_id=task_id)
    return FindOutcome(count, customer_id, ambiguous)
