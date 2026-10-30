# ruff: noqa: E501
"""GET /api/approvals and POST /api/approvals/{id}/decision (API contracts 5.1, 5.3)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from browserpilot.api.csrf import sha256
from browserpilot.api.deps import (
    Engine,
    OperatorMutation,
    Session,
    audit_denied,
    ts,
)
from browserpilot.api.errors import ApiError
from browserpilot.api.routers.tasks import task_view
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.db.repos import users as users_repo

router = APIRouter(prefix="/api/approvals")


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Annotated[str, Field(pattern=r"^(approve|reject)$")]
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    reason: Annotated[str | None, Field(max_length=500)] = None


async def approval_view(conn: Any, row: dict[str, Any]) -> dict[str, Any]:
    task = await tasks_repo.get(conn, row["task_id"])
    decider = (
        await users_repo.get_by_id(conn, row["decided_by"])
        if row["decided_by"] is not None
        else None
    )
    remaining = 0
    if row["status"] == "pending":
        remaining = max(0, int((row["expires_at"] - datetime.now(UTC)).total_seconds()))
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "step_id": str(row["step_id"]),
        "task_instruction_excerpt": (task["instruction"][:160] if task else ""),
        "kind": row["kind"],
        "status": row["status"],
        "summary": row["summary"],
        "payload": row["payload"],
        "payload_hash": row["action_payload_hash"],
        "param_checks": [],  # computed from profile field_param_map in a later slice
        "requested_at": ts(row["requested_at"]),
        "expires_at": ts(row["expires_at"]),
        "seconds_remaining": remaining,
        "decided_by": (
            {"id": str(decider["id"]), "username": str(decider["username"])} if decider else None
        ),
        "decided_at": ts(row["decided_at"]),
        "decision_reason": row["decision_reason"],
        "consumed": row["consumed_at"] is not None,
    }


@router.get("")
async def list_approvals(  # noqa: ANN201
    _sess: Session, engine: Engine, limit: Annotated[int, Query(ge=1, le=200)] = 50
):
    async with engine.connect() as conn:
        rows = await approvals_repo.list_pending(conn, limit)
        rows.sort(key=lambda r: (r["requested_at"], str(r["id"])))  # oldest first (API 5.1)
        return {"items": [await approval_view(conn, r) for r in rows], "next_cursor": None}


@router.post("/{approval_id}/decision")
async def decide(  # noqa: ANN201
    approval_id: uuid.UUID,
    body: DecisionBody,
    request: Request,
    sess: OperatorMutation,
    engine: Engine,
):
    csrf_token = request.headers["x-csrf-token"]  # already verified by OperatorMutation
    async with engine.begin() as conn:
        result = await approvals_repo.decide(
            conn,
            session_token_hash=sess.token_hash,
            csrf_hash=sha256(csrf_token),
            approval_id=approval_id,
            decision=body.decision,
            payload_hash=body.payload_hash,
            reason=body.reason,
        )
    # the function's own audit/expiry writes are committed above; errors are raised afterwards
    if result in ("approved", "rejected"):
        async with engine.connect() as conn:
            row = await approvals_repo.get(conn, approval_id)
            assert row is not None
            task = await tasks_repo.get(conn, row["task_id"])
            assert task is not None
            return {"approval": await approval_view(conn, row), "task": await task_view(conn, task)}
    if result == "forbidden":
        await audit_denied(engine, sess, "POST approval decision")
        raise ApiError(403, "FORBIDDEN", "Your role may not perform this action.")
    errors: dict[str, tuple[int, str, str, str | None]] = {
        "unauthenticated": (401, "UNAUTHENTICATED", "Authentication required.", None),
        "not_found": (404, "NOT_FOUND", "Approval not found.", None),
        "already_decided": (
            409,
            "APPROVAL_ALREADY_DECIDED",
            "The approval was already decided.",
            None,
        ),
        "expired": (
            409,
            "APPROVAL_EXPIRED",
            "The approval expired before a decision was recorded.",
            "APPROVAL_EXPIRED",
        ),
        "cancelled": (409, "APPROVAL_CANCELLED", "The approval was cancelled.", None),
        "hash_mismatch": (
            409,
            "APPROVAL_HASH_MISMATCH",
            "The approval changed; reload it and review again.",
            None,
        ),
        "not_awaiting": (
            409,
            "TASK_NOT_AWAITING_APPROVAL",
            "The task is not awaiting approval.",
            None,
        ),
    }
    mapped = errors.get(result)
    if mapped is None:
        raise ApiError(500, "INTERNAL_ERROR", "Internal error.")
    status, code, message, reason = mapped
    details: dict[str, Any] = {"approval_id": str(approval_id)}
    if result == "already_decided":
        async with engine.connect() as conn:
            row = await approvals_repo.get(conn, approval_id)
            if row:
                details["status"] = row["status"]
    raise ApiError(status, code, message, reason_code=reason, details=details)
