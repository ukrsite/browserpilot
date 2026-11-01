# ruff: noqa: E501
"""GET /api/tasks/{id}/verification (API contracts 4.7, §2.6)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from browserpilot.api.deps import Engine, Session, ts
from browserpilot.api.errors import ApiError
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.db.repos import verification as verification_repo

router = APIRouter()

_NON_TERMINAL = ("PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING")


def _check_view(c: dict[str, Any], at: str | None) -> dict[str, Any]:
    """Stored check -> API check. Verifier dumps carry attempts as an INT (retry count); the contract
    wants a list of {at, outcome, detail} — synthesize the summary attempt when it is not a list."""
    raw = c.get("attempts")
    if isinstance(raw, list) and raw:
        attempts = raw
    else:
        status = str(c.get("status"))
        outcome = "ok" if status == "pass" else ("not_found" if status == "missing" else "error")
        attempts = [{"at": at, "outcome": outcome, "detail": None}]
    return {
        "record": c.get("record"),
        "check": c.get("check"),
        "status": c.get("status"),
        "expected": c.get("expected"),
        "actual": c.get("actual"),
        "attempts": attempts,
    }


@router.get("/api/tasks/{task_id}/verification")
async def get_verification(task_id: uuid.UUID, _sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        row = await tasks_repo.get(conn, task_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "Task not found.")
        report = await verification_repo.get_report(conn, task_id)
        if report is None:
            if str(row["status"]) in _NON_TERMINAL:
                raise ApiError(409, "VERIFICATION_PENDING", "The task has not finished yet.")
            raise ApiError(
                404,
                "VERIFICATION_NOT_AVAILABLE",
                "No verification report exists for this task.",
                reason_code=row["failure_reason"],
            )
        at = ts(report["completed_at"])
        return {
            "task_id": str(report["task_id"]),
            "scope": report["scope"],
            "overall": report["overall"],
            "safety_violation": report["safety_violation"],
            "verifier_identity": report["verifier_identity"],
            "started_at": ts(report["started_at"]),
            "completed_at": at,
            "checks": [_check_view(c, at) for c in report["checks"] or []],
        }
