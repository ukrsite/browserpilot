# ruff: noqa: E501
"""GET /api/audit and GET /api/audit/export (API contracts 6.1, 6.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from browserpilot.api.deps import Engine, Session, decode_cursor, encode_cursor, parse_ts, ts
from browserpilot.api.errors import ApiError
from browserpilot.db import audit
from browserpilot.db.models import ACTOR_TYPE, AUDIT_EVENT_TYPE
from browserpilot.db.repos import audit as audit_repo

router = APIRouter(prefix="/api/audit")


def _field_error(path: str, message: str) -> ApiError:
    return ApiError(
        422,
        "VALIDATION_ERROR",
        "The request is invalid.",
        details={"fields": [{"path": path, "code": "invalid", "message": message}]},
    )


def _view(row: dict[str, Any]) -> dict[str, Any]:
    au = row["actor_user"]
    return {
        "id": int(row["id"]),
        "chain_id": str(row["chain_id"]) if row["chain_id"] is not None else None,
        "task_id": str(row["task_id"]) if row["task_id"] is not None else None,
        "step_id": str(row["step_id"]) if row["step_id"] is not None else None,
        "seq": int(row["seq"]),
        "actor": str(row["actor"]),
        "actor_user": (
            None if au is None else {"id": str(au["id"]), "username": str(au["username"])}
        ),
        "event_type": str(row["event_type"]),
        "payload": row["payload"],
        "prev_hash": str(row["prev_hash"]),
        "hash": str(row["hash"]),
        "created_at": ts(row["created_at"]),
    }


def _validated_filters(
    event_type: list[str] | None, actor: str | None, task_id: uuid.UUID | None,
    frm: str | None, to: str | None,
) -> tuple[list[str] | None, str | None, uuid.UUID | None, datetime | None, datetime | None]:
    """Query strings -> typed filters; every rejection is a 422 VALIDATION_ERROR with details.fields."""
    if event_type is not None and any(e not in AUDIT_EVENT_TYPE for e in event_type):
        raise _field_error("event_type", "unknown audit event type value")
    if actor is not None and actor not in ACTOR_TYPE:
        raise _field_error("actor", "unknown actor value")
    f_from = f_to = None
    try:
        if frm is not None:
            f_from = parse_ts(frm)
        if to is not None:
            f_to = parse_ts(to)
    except ValueError as exc:
        raise _field_error("from" if f_from is None and frm is not None else "to", "timestamp must be RFC 3339") from exc
    if f_from is not None and f_to is not None and f_from >= f_to:
        raise _field_error("from", "from must be before to")
    return event_type, actor, task_id, f_from, f_to


@router.get("")
async def list_audit(  # noqa: ANN201
    _sess: Session,
    engine: Engine,
    event_type: Annotated[list[str] | None, Query()] = None,
    actor: Annotated[str | None, Query()] = None,
    task_id: Annotated[uuid.UUID | None, Query()] = None,
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100000)] = 100,
):
    """API 6.1: newest-filterable chain-ordered page; ``cursor`` is the last id of the previous page."""
    evts, act, tid, frm, to_dt = _validated_filters(event_type, actor, task_id, from_, to)
    after_id: int | None = None
    if cursor is not None:
        d = decode_cursor(cursor)
        try:
            after_id = int(d["i"])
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
        rows = await audit_repo.list_events(
            conn,
            event_types=evts,
            actor=act,
            task_id=tid,
            frm=frm,
            to=to_dt,
            after_id=after_id,
            limit=limit + 1,
        )
        items = [_view(r) for r in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = encode_cursor({"i": int(rows[limit - 1]["id"])})
    return {"items": items, "next_cursor": next_cursor}


@router.get("/export")
async def export_audit(  # noqa: ANN201
    sess: Session,
    engine: Engine,
    event_type: Annotated[list[str] | None, Query()] = None,
    actor: Annotated[str | None, Query()] = None,
    task_id: Annotated[uuid.UUID | None, Query()] = None,
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: Annotated[str | None, Query()] = None,
):
    """API 6.2: the whole filtered set as a JSON array, audited as ``audit.exported`` before the body leaves."""
    evts, act, tid, frm, to_dt = _validated_filters(event_type, actor, task_id, from_, to)
    async with engine.begin() as conn:
        rows = await audit_repo.fetch_all_events(
            conn, event_types=evts, actor=act, task_id=tid, frm=frm, to=to_dt
        )
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            actor_user_id=sess.user_id,
            event_type="audit.exported",
            payload={
                "filters": {
                    "event_type": evts,
                    "actor": act,
                    "task_id": str(tid) if tid is not None else None,
                    "from": frm.isoformat() if frm is not None else None,
                    "to": to_dt.isoformat() if to_dt is not None else None,
                },
                "row_count": len(rows),
            },
        )
        body = [_view(r) for r in rows]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return JSONResponse(
        body,
        headers={
            "Content-Disposition": f'attachment; filename="audit-{stamp}.json"',
            "X-Total-Events": str(len(body)),
        },
    )
