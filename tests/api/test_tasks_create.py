# ruff: noqa: E501
"""Task submission: validation, profile gate, idempotent replay (API contracts 4.1, TC-2.4/2.7/2.8/2.18)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import ORIGIN, as_role, assert_envelope

pytestmark = pytest.mark.db

GOOD = {"instruction": "create customer Beta Heating"}


def headers(csrf: str, **extra: str) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf, **extra}


@pytest.mark.tc("TC-2.4")
def test_create_and_idempotent_replay(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    key = f"idem-{uuid.uuid4()}"
    r1 = SQLX.arun(
        client.post("/api/tasks", json=GOOD, headers=headers(u["csrf"], **{"Idempotency-Key": key}))
    )
    assert r1.status_code == 201, r1.text
    assert r1.headers["location"].startswith("/api/tasks/")
    r2 = SQLX.arun(
        client.post("/api/tasks", json=GOOD, headers=headers(u["csrf"], **{"Idempotency-Key": key}))
    )
    assert r2.status_code == 200, r2.text
    assert r2.headers.get("idempotent-replay") == "true"
    assert r2.json()["id"] == r1.json()["id"]
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 1
    created = SQLX.val(
        "bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'task.created'"
    )
    dup = SQLX.val(
        "bp_owner",
        "SELECT count(*) FROM audit_events WHERE event_type = 'task.duplicate_suppressed'",
    )
    assert (created, dup) == (1, 1)
    # the suppressed audit payload carries only the key digest
    payload = str(
        SQLX.val(
            "bp_owner",
            "SELECT payload FROM audit_events WHERE event_type = 'task.duplicate_suppressed'",
        )
    )
    assert key not in payload and "idempotency_key_sha256" in payload


@pytest.mark.tc("TC-2.7")
def test_invalid_bodies_are_422_and_leave_no_rows(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    cases: list[tuple[Any, str]] = [
        ({"instruction": ""}, "instruction"),
        ({"instruction": "   \t "}, "instruction"),
        ({"instruction": "x" * 2001}, "instruction"),
        ({"target_profile": "mock_business_app"}, "instruction"),
        ({"instruction": "ok", "evil": 1}, "evil"),
        ({"instruction": "ok", "target_profile": "Bad Profile!"}, "target_profile"),
        ({}, "instruction"),
    ]
    for body, path in cases:
        r = SQLX.arun(client.post("/api/tasks", json=body, headers=headers(u["csrf"])))
        assert r.status_code == 422, (body, r.status_code, r.text[:200])
        err = assert_envelope(r, "VALIDATION_ERROR", 422)
        field_paths = [f["path"] for f in err["details"]["fields"]]
        assert path in field_paths or (path == "instruction" and len(field_paths) == 1), (
            body,
            field_paths,
        )
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 0
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'task.created'")
        == 0
    )


@pytest.mark.tc("TC-2.7")
def test_malformed_idempotency_key_is_422(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    for bad in ("has spaces", "!" * 5, "x" * 129):
        r = SQLX.arun(
            client.post(
                "/api/tasks", json=GOOD, headers=headers(u["csrf"], **{"Idempotency-Key": bad})
            )
        )
        assert r.status_code == 422, (bad, r.text[:120])
        err = assert_envelope(r, "VALIDATION_ERROR", 422)
        assert err["details"]["fields"][0]["path"] == "Idempotency-Key"
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 0


@pytest.mark.tc("TC-2.8")
def test_unknown_and_disabled_profile_rejected(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    u = as_role(SQLX, client)
    pid = scn.profile()
    SQLX.run("bp_owner", "UPDATE browser_profiles SET enabled = false WHERE id = $1", pid)
    r = SQLX.arun(
        client.post(
            "/api/tasks",
            json={"instruction": "x", "target_profile": pid},
            headers=headers(u["csrf"]),
        )
    )
    assert r.status_code == 422
    err = assert_envelope(r, "VALIDATION_ERROR", 422)
    assert err["details"]["fields"][0]["code"] == "unknown_profile"
    r = SQLX.arun(
        client.post(
            "/api/tasks",
            json={"instruction": "x", "target_profile": "nope_not_real"},
            headers=headers(u["csrf"]),
        )
    )
    assert r.status_code == 422
    assert (
        assert_envelope(r, "VALIDATION_ERROR", 422)["details"]["fields"][0]["code"]
        == "unknown_profile"
    )
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 0


@pytest.mark.tc("TC-2.18")
def test_instruction_length_boundary(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    r = SQLX.arun(
        client.post("/api/tasks", json={"instruction": "a" * 2000}, headers=headers(u["csrf"]))
    )
    assert r.status_code == 201
    r = SQLX.arun(
        client.post("/api/tasks", json={"instruction": "a" * 2001}, headers=headers(u["csrf"]))
    )
    assert r.status_code == 422
    err = assert_envelope(r, "VALIDATION_ERROR", 422)
    assert err["details"]["fields"][0]["path"] == "instruction"
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 1


@pytest.mark.tc("TC-2.4")
def test_task_view_shape_matches_contract(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    """§2.2 Task fields on a fresh PENDING task, plus queue_position."""
    u = as_role(SQLX, client)
    r = SQLX.arun(client.post("/api/tasks", json=GOOD, headers=headers(u["csrf"])))
    t = r.json()
    g = SQLX.arun(client.get(f"/api/tasks/{t['id']}"))
    assert g.status_code == 200
    v = g.json()
    assert set(v) == {
        "id",
        "instruction",
        "target_profile",
        "status",
        "failure_reason",
        "failure_detail",
        "params",
        "customer_lookup",
        "limits",
        "created_by",
        "created_at",
        "started_at",
        "finished_at",
        "queue_position",
        "step_count",
        "approval_wait_seconds",
        "pending_approval_id",
        "needs_operator_review",
        "needs_review_reason",
        "verification_overdue",
        "partially_completed",
        "created_records",
        "finish",
        "metrics",
        "verification",
    }
    assert v["status"] == "PENDING"
    assert v["queue_position"] == 1
    assert v["created_by"] == {"id": str(u["id"]), "username": u["username"]}
    assert v["verification"] == {"available": False, "overall": None}
    assert v["partially_completed"] is False
    assert v["failure_reason"] is None
    assert v["limits"] == {
        "max_steps": 40,
        "max_wall_clock_seconds": 600,
        "max_consecutive_failures": 3,
        "approval_timeout_seconds": 1800,
    }
    # §2.2 list view: the same object minus params, limits, metrics, finish
    s = (SQLX.arun(client.get("/api/tasks"))).json()["items"][0]
    assert all(k not in s for k in ("params", "limits", "metrics", "finish")), sorted(s)
    assert s["id"] == v["id"] and s["status"] == "PENDING" and s["queue_position"] == 1
