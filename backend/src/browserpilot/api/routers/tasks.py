# ruff: noqa: E501
"""POST /api/tasks and GET /api/tasks/{id} (API contracts 4.1, 4.3)."""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Annotated, Any

import rfc8785
import sqlalchemy as sa
from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.api.deps import (
    Engine,
    OperatorMutation,
    Session,
    Settings,
    decode_cursor,
    encode_cursor,
    parse_ts,
    ts,
)
from browserpilot.api.errors import ApiError
from browserpilot.db import audit
from browserpilot.db.models import TASK_STATUS
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import snapshots as snapshots_repo
from browserpilot.db.repos import steps as steps_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.db.repos import users as users_repo
from browserpilot.db.repos import verification as verification_repo

router = APIRouter(prefix="/api/tasks")
snapshots_router = APIRouter(prefix="/api/snapshots")

DEFAULT_PROFILE = "mock_business_app"
_IDEM = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_TERMINAL = ("SUCCEEDED", "FAILED", "CANCELLED")


class CreateTaskBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    instruction: Annotated[str, Field(min_length=1, max_length=2000)]
    target_profile: Annotated[
        str, Field(min_length=3, max_length=41, pattern=r"^[a-z][a-z0-9_]{2,40}$")
    ] = DEFAULT_PROFILE

    @field_validator("instruction")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("instruction must not be blank")
        return v


async def task_view(conn: AsyncConnection, row: dict[str, Any]) -> dict[str, Any]:
    """Task object (API 2.2) from what the bp_api role can read; fields owned by later slices are null/empty."""
    creator = await users_repo.get_by_id(conn, row["created_by"])
    pending = await approvals_repo.get_pending_for_task(conn, row["id"])
    qpos = await tasks_repo.queue_position(conn, row["id"]) if row["status"] == "PENDING" else None
    records = row["created_records"] or []
    finish = (
        {"outcome": row["finish_outcome"], "summary": row["summary_display"]}
        if row["finish_outcome"]
        else None
    )
    report = await verification_repo.get_report(conn, row["id"])
    return {
        "id": str(row["id"]),
        "instruction": row["instruction"],
        "target_profile": row["target_profile"],
        "status": row["status"],
        "failure_reason": row["failure_reason"],
        "failure_detail": row["failure_detail"],
        "params": row["params"],
        "customer_lookup": (row["plan_state"] or {}).get("customer_lookup"),
        "limits": row["limits"],
        "created_by": {
            "id": str(row["created_by"]),
            "username": str(creator["username"]) if creator else None,
        },
        "created_at": ts(row["created_at"]),
        "started_at": ts(row["started_at"]),
        "finished_at": ts(row["finished_at"]),
        "queue_position": qpos,
        "step_count": row["step_count"],
        "approval_wait_seconds": row["approval_wait_seconds"],
        "pending_approval_id": str(pending["id"]) if pending else None,
        "needs_operator_review": row["needs_operator_review"],
        "needs_review_reason": row["needs_review_reason"],
        "verification_overdue": bool(row["verification_overdue_at"])
        and row["status"] == "VERIFYING",
        "partially_completed": row["status"] != "SUCCEEDED" and len(records) > 0,
        "created_records": records,
        "finish": finish,
        "metrics": row["metrics"],
        "verification": {"available": report is not None, "overall": report["overall"] if report else None},
    }


def _request_hash(instruction: str, profile: str) -> str:
    canon = rfc8785.dumps({"instruction": instruction, "target_profile": profile})
    return hashlib.sha256(canon).hexdigest()


@router.post("", status_code=201)
async def create_task(  # noqa: ANN201
    body: CreateTaskBody,
    sess: OperatorMutation,
    settings: Settings,
    engine: Engine,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if idempotency_key is not None and not _IDEM.match(idempotency_key):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "The request is invalid.",
            details={
                "fields": [{"path": "Idempotency-Key", "code": "invalid", "message": "invalid key"}]
            },
        )
    req_hash = _request_hash(body.instruction, body.target_profile) if idempotency_key else None

    async def replay(conn: AsyncConnection, existing: dict[str, Any]) -> JSONResponse:
        if existing["idempotency_request_hash"] != req_hash:
            raise ApiError(
                422,
                "IDEMPOTENCY_KEY_REUSED",
                "This Idempotency-Key was used with a different request.",
            )
        await audit.append(
            conn,
            task_id=existing["id"],
            actor="system",
            event_type="task.duplicate_suppressed",
            payload={
                "idempotency_key_sha256": hashlib.sha256(idempotency_key.encode()).hexdigest()
            },  # type: ignore[union-attr]
        )
        view = await task_view(conn, existing)
        return JSONResponse(
            view,
            status_code=200,
            headers={"Idempotent-Replay": "true", "Location": f"/api/tasks/{existing['id']}"},
        )

    for attempt in range(2):
        try:
            async with engine.begin() as conn:
                profile = (
                    await conn.execute(
                        sa.text("SELECT enabled FROM browser_profiles WHERE id = :p"),
                        {"p": body.target_profile},
                    )
                ).scalar_one_or_none()
                if profile is None or not profile:
                    raise ApiError(
                        422,
                        "VALIDATION_ERROR",
                        "The request is invalid.",
                        details={
                            "fields": [
                                {
                                    "path": "target_profile",
                                    "code": "unknown_profile",
                                    "message": "unknown or disabled profile",
                                }
                            ]
                        },
                    )
                if idempotency_key:
                    existing = await tasks_repo.find_by_idempotency_key(
                        conn, sess.user_id, idempotency_key
                    )
                    if existing is not None:
                        return await replay(conn, existing)
                task_id = await tasks_repo.insert_task(
                    conn,
                    instruction=body.instruction,
                    target_profile=body.target_profile,
                    limits=settings.limits,
                    created_by=sess.user_id,
                    idempotency_key=idempotency_key,
                    idempotency_request_hash=req_hash,
                )
                await audit.append(
                    conn,
                    task_id=task_id,
                    actor="user",
                    event_type="task.created",
                    payload={"target_profile": body.target_profile},
                    actor_user_id=sess.user_id,
                )
                row = await tasks_repo.get(conn, task_id)
                assert row is not None
                view = await task_view(conn, row)
            return JSONResponse(
                view, status_code=201, headers={"Location": f"/api/tasks/{task_id}"}
            )
        except IntegrityError:
            # concurrent same-key request won the unique index: resolve as a replay on the next pass
            if attempt == 1 or not idempotency_key:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


@router.get("/{task_id}")
async def get_task(task_id: uuid.UUID, _sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        row = await tasks_repo.get(conn, task_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Task not found.")
        return await task_view(conn, row)


@router.get("")
async def list_tasks(  # noqa: ANN201
    _sess: Session,
    engine: Engine,
    status: Annotated[list[str] | None, Query()] = None,
    profile: Annotated[str | None, Query()] = None,
    created_by: Annotated[uuid.UUID | None, Query()] = None,
    partially_completed: Annotated[bool | None, Query()] = None,
    needs_operator_review: Annotated[bool | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    if status is not None and any(s not in TASK_STATUS for s in status):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "The request is invalid.",
            details={
                "fields": [
                    {"path": "status", "code": "invalid", "message": "unknown task status value"}
                ]
            },
        )
    key: tuple[object, uuid.UUID] | None = None
    if cursor is not None:
        d = decode_cursor(cursor)
        try:
            key = (parse_ts(str(d["k"])), uuid.UUID(str(d["i"])))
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
        rows = await tasks_repo.list_tasks(
            conn,
            statuses=status,
            profile=profile,
            created_by=created_by,
            partially_completed=partially_completed,
            needs_operator_review=needs_operator_review,
            key=key,
            limit=limit + 1,
        )
        items: list[dict[str, Any]] = []
        for row in rows[:limit]:
            v = await task_view(conn, row)
            for drop in ("params", "limits", "metrics", "finish"):
                v.pop(drop)
            items.append(v)
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = encode_cursor({"k": ts(last["created_at"]), "i": str(last["id"])})
    return {"items": items, "next_cursor": next_cursor}


class CancelBody(BaseModel):
    """Contract 4.4: the cancel request carries no fields; anything else is a validation error, not a cancel."""

    model_config = ConfigDict(extra="forbid")


_CANCEL_BODY = CancelBody()  # module-level default (B008): the model is empty, so sharing it is safe


@router.post("/{task_id}/cancel")
async def cancel_task(
    task_id: uuid.UUID, sess: OperatorMutation, engine: Engine, body: CancelBody = _CANCEL_BODY
):  # noqa: ANN201
    """Operator cancel (API 4.4): one transition, one cancel event; open approvals cancel in the same tx."""
    async with engine.begin() as conn:
        row = await tasks_repo.get(conn, task_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Task not found.")
        if str(row["status"]) in _TERMINAL:
            raise ApiError(
                409,
                "TASK_ALREADY_TERMINAL",
                "The task is already in a terminal state.",
                reason_code=row["failure_reason"],
            )
        prev = await tasks_repo.cancel(conn, task_id)
        if prev is None:  # lost the race to an orchestrator transition: report as terminal
            fresh = await tasks_repo.get(conn, task_id)
            raise ApiError(
                409,
                "TASK_ALREADY_TERMINAL",
                "The task is already in a terminal state.",
                reason_code=fresh["failure_reason"] if fresh else None,
            )
        await audit.append(
            conn,
            task_id=task_id,
            actor="user",
            event_type="task.cancel_requested",
            payload={"from": prev},
            actor_user_id=sess.user_id,
        )
        await audit.append(
            conn,
            task_id=task_id,
            actor="user",
            event_type="task.state_changed",
            payload={"from": prev, "to": "CANCELLED"},
            actor_user_id=sess.user_id,
        )
        if prev == "AWAITING_APPROVAL":
            await approvals_repo.cancel_pending(conn, task_id, "task_cancelled")
        after = await tasks_repo.get(conn, task_id)
        assert after is not None
        return await task_view(conn, after)


def _step_view(row: dict[str, Any]) -> dict[str, Any]:
    appr = row["approval"]
    execution = (
        None
        if row["resolved_target"] is None and row["execution_result"] is None
        else {"result": row["execution_result"], "resolved_target": row["resolved_target"]}
    )
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "seq": int(row["seq"]),
        "action_type": row["action_type"],
        "action": row["proposed_action"],
        "rationale": row["rationale"],
        "validation": {"result": row["validation_result"], "errors": row["validation_errors"] or []},
        "policy_class": row["policy_class"],
        "state": row["state"],
        "approval": (
            None
            if appr is None
            else {"id": str(appr["id"]), "status": appr["status"], "payload_hash": appr["payload_hash"]}
        ),
        "execution": execution,
        "snapshot_id": str(row["snapshot_id"]) if row["snapshot_id"] is not None else None,
        "snapshot_sha256": str(row["snapshot_sha256"]) if row["snapshot_sha256"] is not None else None,
        "created_at": ts(row["created_at"]),
        "started_at": ts(row["started_at"]),
        "finished_at": ts(row["finished_at"]),
    }


@router.get("/{task_id}/steps")
async def get_task_steps(  # noqa: ANN201
    task_id: uuid.UUID,
    _sess: Session,
    engine: Engine,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
):
    async with engine.connect() as conn:
        if await tasks_repo.get(conn, task_id) is None:
            raise ApiError(404, "NOT_FOUND", "Task not found.")
        rows = await steps_repo.page_after(conn, task_id, after_seq=after_seq, limit=limit)
        return {
            "items": [_step_view(x) for x in rows],
            # page-scoped cursor: the UI resumes with last_seq, so it must never jump past unreturned rows
            "last_seq": max((x["seq"] for x in rows), default=after_seq),
        }


@snapshots_router.get("/{snapshot_id}")
async def get_snapshot(snapshot_id: uuid.UUID, _sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        row = await snapshots_repo.get(conn, snapshot_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Snapshot not found.")
        return {
            "id": str(row["id"]),
            "task_id": str(row["task_id"]),
            "snapshot_seq": int(row["snapshot_seq"]),
            "content_sha256": str(row["content_sha256"]),
            "created_at": ts(row["created_at"]),
            "expires_at": ts(row["expires_at"]),
            "snapshot": row["content"],
        }


__all__ = ["Response", "router", "snapshots_router", "task_view"]
