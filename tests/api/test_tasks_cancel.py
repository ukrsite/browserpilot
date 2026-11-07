# ruff: noqa: E501
"""POST /api/tasks/{id}/cancel (API contracts 4.4; TC-14.6 / 14.8 / 13.12)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import ORIGIN, add_user, as_role, assert_envelope, login, mut_headers

pytestmark = pytest.mark.db


@pytest.mark.tc("TC-14.6")
def test_cancel_each_terminal_state(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    cancel_count = (
        "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'task.cancel_requested'"
    )
    for state, reason in (("SUCCEEDED", None), ("FAILED", "PLAN_EXHAUSTED"), ("CANCELLED", None)):
        t = scn.task(state=state)
        # The cancel path that made a CANCELLED task terminal legitimately left exactly one
        # task.cancel_requested event (TC-14.11's pin); the other two states never saw one.
        # What TC-14.6 claims about the REJECTED POST is that it changes nothing -- so the
        # count is snapshotted across the request, not pinned to zero (a ==0 here would fail
        # on the fixture's own faithful cancel event, not on any product behaviour).
        n_before = SQLX.val("bp_owner", cancel_count, t.id)
        assert n_before == (1 if state == "CANCELLED" else 0), (state, n_before)
        r = SQLX.arun(
            client.post(
                f"/api/tasks/{t.id}/cancel", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
            )
        )
        assert r.status_code == 409, (state, r.text[:150])
        err = assert_envelope(r, "TASK_ALREADY_TERMINAL", 409)
        assert err["reason_code"] == reason, (state, err)
        assert t.status == state
        assert SQLX.val("bp_owner", cancel_count, t.id) == n_before, (state, t.id)


@pytest.mark.tc("TC-14.8")
def test_cancel_unknown_task_is_404(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    as_role(SQLX, client)
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    r = SQLX.arun(
        client.post(
            f"/api/tasks/{uuid.uuid4()}/cancel", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
        )
    )
    assert_envelope(r, "NOT_FOUND", 404)


@pytest.mark.tc("TC-14.6")
def test_cancel_running_task_transitions_once(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    t = scn.task(state="RUNNING")
    r = SQLX.arun(
        client.post(f"/api/tasks/{t.id}/cancel", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    )
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "CANCELLED"
    assert v["finished_at"] is not None
    assert SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t.id) == "CANCELLED"
    events = SQLX.run(
        "bp_owner",
        "SELECT event_type, actor FROM audit_events WHERE task_id = $1 AND event_type IN "
        "('task.cancel_requested','task.state_changed') ORDER BY seq",
        t.id,
    )
    types = [e["event_type"] for e in events]
    assert types.count("task.cancel_requested") == 1
    assert "task.state_changed" in types
    assert all(e["actor"] == "user" for e in events if e["event_type"] == "task.cancel_requested")
    # second cancel on the now-terminal task: 409, and no second cancel event (UC-14-EC3)
    r = SQLX.arun(
        client.post(f"/api/tasks/{t.id}/cancel", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    )
    assert_envelope(r, "TASK_ALREADY_TERMINAL", 409)
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'task.cancel_requested'",
            t.id,
        )
        == 1
    )


@pytest.mark.tc("TC-14.6")
def test_cancel_pending_cancels_open_approval_atomically(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    t = scn.task(state="AWAITING_APPROVAL")
    r = SQLX.arun(
        client.post(f"/api/tasks/{t.id}/cancel", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    )
    assert r.status_code == 200
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval)
        == "cancelled"
    )
    kinds = [
        e["event_type"]
        for e in SQLX.run(
            "bp_owner",
            "SELECT event_type FROM audit_events WHERE task_id = $1 AND event_type IN "
            "('approval.cancelled','task.cancel_requested','task.state_changed') "
            "AND payload->>'trigger' IS DISTINCT FROM 'test'",  # scn fixtures stamp their transitions with trigger=test
            t.id,
        )
    ]
    assert sorted(kinds) == sorted(
        ["approval.cancelled", "task.cancel_requested", "task.state_changed"]
    )


@pytest.mark.tc("TC-13.12")
def test_denied_cancels_are_audited(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    t = scn.task(state="RUNNING")
    # authenticated auditor denial carries the acting user id
    aud = add_user(SQLX, role="auditor")
    r = SQLX.arun(login(client, aud))
    csrf = r.json()["csrf_token"]
    r = SQLX.arun(client.post(f"/api/tasks/{t.id}/cancel", headers=mut_headers(csrf)))
    assert_envelope(r, "FORBIDDEN", 403)
    ev = SQLX.one(
        "bp_owner",
        "SELECT actor, actor_user_id, payload FROM audit_events WHERE event_type = 'access.denied'",
    )
    assert ev["actor"] == "user"
    assert str(ev["actor_user_id"]) == str(aud["id"])
    assert str(t.id) not in str(
        ev["payload"]
    )  # attempted is "POST /api/tasks/{id}/cancel" style path
    assert t.status == "RUNNING"
    client.cookies.clear()
    # unauthenticated denial: same event type, NULL actor_user_id (PRD v0.6 FR-62)
    r = SQLX.arun(client.post(f"/api/tasks/{t.id}/cancel", headers={"Origin": ORIGIN}))
    assert_envelope(r, "UNAUTHENTICATED", 401)
    ev = SQLX.one(
        "bp_owner",
        "SELECT actor_user_id FROM audit_events WHERE event_type = 'access.denied' ORDER BY id DESC LIMIT 1",
    )
    assert ev["actor_user_id"] is None
    assert t.status == "RUNNING"
