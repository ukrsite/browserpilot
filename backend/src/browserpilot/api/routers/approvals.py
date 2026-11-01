# ruff: noqa: E501
"""GET /api/approvals[/id] and POST /api/approvals/{id}/decision (API contracts 5.1-5.3)."""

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
    decode_cursor,
    encode_cursor,
    parse_ts,
    route_template,
    ts,
)
from browserpilot.api.errors import ApiError
from browserpilot.api.routers.tasks import task_view
from browserpilot.db.models import APPROVAL_STATUS
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import profiles as profiles_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.db.repos import users as users_repo

router = APIRouter(prefix="/api/approvals")


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Annotated[str, Field(pattern=r"^(approve|reject)$")]
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    reason: Annotated[str | None, Field(max_length=500)] = None


def _resolve(params: Any, dotted: str) -> Any:
    cur = params
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


async def _param_checks(
    conn: Any, task: dict[str, Any] | None, payload: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Field-vs-plan checks via the profile's field_param_map for the payload's page path (API 2.4, R3)."""
    if not task or not payload:
        return []
    fields = payload.get("fields")
    path = (payload.get("page") or {}).get("path")
    if not isinstance(fields, list) or not isinstance(path, str):
        return []
    prof = await profiles_repo.get(conn, str(task["target_profile"]))
    mapping = ((prof or {}).get("config") or {}).get("field_param_map") or {}
    mapping = mapping.get(path) or {}
    out: list[dict[str, Any]] = []
    for item in fields:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        name = str(item["name"])
        if name not in mapping:
            continue
        param = str(mapping[name])
        expected = _resolve(task.get("params"), param)
        observed = item.get("value")
        out.append(
            {
                "field": name,
                "param": param,
                "expected": expected,
                "observed": observed,
                "matches": expected == observed,
            }
        )
    return out


async def approval_view(conn: Any, row: dict[str, Any]) -> dict[str, Any]:
    task = await tasks_repo.get(conn, row["task_id"])
    decider = (
        await users_repo.get_by_id(conn, row["decided_by"])
        if row["decided_by"] is not None
        else None
    )
    remaining: int | None = None
    if row["status"] == "pending":
        remaining = max(0, int((row["expires_at"] - datetime.now(UTC)).total_seconds()))
    payload = row["payload"]
    checks = await _param_checks(conn, task, payload)
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "step_id": str(row["step_id"]),
        "task_instruction_excerpt": (task["instruction"][:160] if task else ""),
        "kind": row["kind"],
        "status": row["status"],
        "summary": row["summary"],
        # a bare {} payload renders as its default view; a real payload passes through untouched
        "payload": {"fields": [], "action": None} if not payload else payload,
        "payload_hash": row["action_payload_hash"],
        "param_checks": checks,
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
    _sess: Session,
    engine: Engine,
    status: Annotated[list[str] | None, Query()] = None,
    task_id: Annotated[uuid.UUID | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """API 5.1: pending queue oldest-first, then decided newest-first; keyset cursor over both sections."""
    statuses = status if status is not None else ["pending"]
    if any(s not in APPROVAL_STATUS for s in statuses):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "The request is invalid.",
            details={
                "fields": [
                    {"path": "status", "code": "invalid", "message": "unknown approval status value"}
                ]
            },
        )
    key: tuple[int, datetime, uuid.UUID] | None = None
    if cursor is not None:
        d = decode_cursor(cursor)
        try:
            key = (int(d["g"]), parse_ts(str(d["k"])), uuid.UUID(str(d["i"])))
            if key[0] not in (0, 1):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "The request is invalid.",
                details={
                    "fields": [
                        {
                            "path": "cursor",
                            "code": "invalid_cursor",
                            "message": "cursor is not a valid page marker",
                        }
                    ]
                },
            ) from exc
    async with engine.connect() as conn:
        rows = await approvals_repo.list_approvals(
            conn, statuses=statuses, task_id=task_id, cursor=key, limit=limit + 1
        )
        items = [await approval_view(conn, r) for r in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            pend = last["status"] == "pending"
            key_ts = last["requested_at"] if pend else (last["decided_at"] or last["requested_at"])
            next_cursor = encode_cursor({"g": 0 if pend else 1, "k": ts(key_ts), "i": str(last["id"])})
        return {"items": items, "next_cursor": next_cursor}


@router.get("/{approval_id}")
async def get_approval(approval_id: uuid.UUID, _sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        row = await approvals_repo.get(conn, approval_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Approval not found.")
        return await approval_view(conn, row)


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
        await audit_denied(engine, sess, route_template(request))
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
