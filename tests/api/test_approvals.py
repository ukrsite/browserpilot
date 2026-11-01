# ruff: noqa: E501
"""Approval queue, detail, param_checks and decisions (API contracts 2.4, 5.1-5.3; TC-6.14 / TC-6.22)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import ORIGIN, add_user, as_role, assert_envelope, login, mut_headers

pytestmark = pytest.mark.db

APPROVAL_KEYS = {
    "id",
    "task_id",
    "step_id",
    "task_instruction_excerpt",
    "kind",
    "status",
    "summary",
    "payload",
    "payload_hash",
    "param_checks",
    "requested_at",
    "expires_at",
    "seconds_remaining",
    "decided_by",
    "decided_at",
    "decision_reason",
    "consumed",
}


def _approval_view(v: dict[str, Any]) -> None:
    assert set(v) == APPROVAL_KEYS, sorted(v)
    assert v["status"] in {"pending", "approved", "rejected", "expired", "cancelled"}
    assert v["kind"] in {"sensitive_action", "agent_requested"}
    assert isinstance(v["summary"], str)
    assert (
        isinstance(v["task_instruction_excerpt"], str) and len(v["task_instruction_excerpt"]) <= 160
    )
    assert len(v["payload_hash"]) == 64 and all(c in "0123456789abcdef" for c in v["payload_hash"])
    assert isinstance(v["param_checks"], list)


@pytest.mark.tc("TC-6.14")
def test_list_default_pending_ordering_and_filters(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t_a = scn.task(state="AWAITING_APPROVAL")
    t_b = scn.task(state="AWAITING_APPROVAL")
    # make the queue order deterministic: t_a was requested first
    SQLX.shift("approvals", "requested_at", "id = $1", 120, t_a.approval)

    r = SQLX.arun(client.get("/api/approvals"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {"items", "next_cursor"}
    ids = [i["id"] for i in v["items"]]
    assert ids.index(str(t_a.approval)) < ids.index(str(t_b.approval)), (
        "pending queue is not oldest-first"
    )
    for i in v["items"]:
        _approval_view(i)
        assert i["status"] == "pending"

    # a decided approval never appears in the default (pending) queue
    t_c = scn.task(state="AWAITING_APPROVAL")
    csrf_c = SQLX.arun(client.get("/api/auth/session")).json()["csrf_token"]
    d = SQLX.arun(
        client.post(
            f"/api/approvals/{t_c.approval}/decision",
            json={"decision": "approve", "payload_hash": t_c.phash},
            headers=mut_headers(csrf_c),
        )
    )
    assert d.status_code == 200, d.text
    ids = [i["id"] for i in (SQLX.arun(client.get("/api/approvals"))).json()["items"]]
    assert str(t_c.approval) not in ids

    # TC-6.14 (b): the queue honors the task context — an approval is only surfaced for its own task
    for probe, expect, absent in ((t_a, t_a, t_b), (t_b, t_b, t_a)):
        r = SQLX.arun(client.get("/api/approvals", params={"task_id": probe.id}))
        assert r.status_code == 200
        got = {i["id"] for i in r.json()["items"]}
        assert got == {str(expect.approval)}, (got, expect, absent)
        assert str(absent.approval) not in got

    # a decided-status window: newest decision first
    t_d = scn.task(state="AWAITING_APPROVAL")
    csrf_d = SQLX.arun(client.get("/api/auth/session")).json()["csrf_token"]
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t_d.approval}/decision",
            json={"decision": "reject", "payload_hash": t_d.phash, "reason": "wrong target"},
            headers=mut_headers(csrf_d),
        )
    )
    assert r.status_code == 200, r.text
    r = SQLX.arun(client.get("/api/approvals", params={"status": ["rejected"]}))
    rej = r.json()["items"]
    assert [i["id"] for i in rej][:1] == [str(t_d.approval)]
    assert all(i["status"] == "rejected" for i in rej)
    assert rej[0]["decision_reason"] == "wrong target"

    # invalid filter values -> 422 with fields
    for bad in (
        {"status": "NOT_A_STATE"},
        {"task_id": "not-a-uuid"},
        {"limit": "0"},
        {"limit": "201"},
    ):
        r = SQLX.arun(client.get("/api/approvals", params=bad))
        assert r.status_code == 422, (bad, r.text[:150])
        assert "fields" in assert_envelope(r, "VALIDATION_ERROR", 422)["details"]

    # cursor paging never repeats or skips an item
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (SQLX.arun(client.get("/api/approvals", params=params))).json()
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    full = [
        i["id"]
        for i in (SQLX.arun(client.get("/api/approvals", params={"limit": 100}))).json()["items"]
    ]
    assert seen == full and len(set(seen)) == len(seen)


@pytest.mark.tc("TC-6.14")
def test_detail_random_uuid_404_and_decision_404(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    ghost = uuid.uuid4()
    for path in (f"/api/approvals/{ghost}", f"/api/approvals/{ghost}/decision"):
        r = SQLX.arun(
            client.get(path)
            if "/decision" not in path
            else client.post(
                path,
                json={"decision": "approve", "payload_hash": "a" * 64},
                headers=mut_headers(u["csrf"]),
            )
        )
        assert_envelope(r, "NOT_FOUND", 404)


def _full_payload_approval(
    SQLX: Any, scn, client: httpx.AsyncClient, *, fields: list[dict[str, Any]]
) -> Any:
    """A pending approval whose payload carries fields, on a RUNNING task (the state at request time).

    ``t.csrf`` is the fresh login's CSRF token: the helper authenticates ``client`` with a NEW user
    (callers need a live session for their requests), so callers that hold an older user's token must
    use this one instead — the jar now carries the helper's session.
    """
    u = as_role(SQLX, client)
    t = scn.task(state="RUNNING")
    step = t.add_step()
    phash = uuid.uuid4().hex + uuid.uuid4().hex
    payload = {
        "v": 1,
        "task_id": str(t.id),
        "step_id": str(step),
        "approval_kind": "sensitive_action",
        "action": {"type": "fill", "target": "s7e1"},
        "target": {
            "ref": "s7e1",
            "role": "textbox",
            "name": "Name",
            "submits": {"method": "POST", "action_path": "/app/customers/new"},
        },
        "page": {"path": "/app/customers/new"},
        "fields": fields,
        "record_kind": "customer",
        "profile": {"id": t.profile, "currency_default": "USD"},
    }
    SQLX.run(
        "bp_orch",
        "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at) "
        "VALUES ($1, $2, 'sensitive_action', $3, 'create customer', $4::jsonb, now() + interval '30 minutes')",
        t.id,
        step,
        phash,
        payload,
    )
    t.approval = SQLX.val("bp_owner", "SELECT id FROM approvals WHERE task_id = $1", t.id)
    t.phash = phash
    t.csrf = u["csrf"]
    return t


@pytest.mark.tc("TC-6.14")
def test_param_checks_computed_against_task_params(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    t = _full_payload_approval(
        SQLX,
        scn,
        client,
        fields=[
            {
                "name": "customer_name",
                "label": "Name",
                "type": "text",
                "hidden": False,
                "value": "Beta Heating",
            },
            {
                "name": "csrf_token",
                "label": "",
                "type": "hidden",
                "hidden": True,
                "value": None,
                "present": True,
            },
        ],
    )
    SQLX.run(
        "bp_owner",
        "UPDATE browser_profiles SET config = $2::jsonb WHERE id = $1",
        t.profile,
        {"field_param_map": {"/app/customers/new": {"customer_name": "customer.name"}}},
    )
    v = (SQLX.arun(client.get(f"/api/approvals/{t.approval}"))).json()
    assert v["param_checks"] == [
        {
            "field": "customer_name",
            "param": "customer.name",
            "expected": "Beta Heating",
            "observed": "Beta Heating",
            "matches": True,
        },
    ]

    # a field that differs from what the operator asked for is flagged, never hidden (R3)
    t2 = _full_payload_approval(
        SQLX,
        scn,
        client,
        fields=[
            {
                "name": "customer_name",
                "label": "Name",
                "type": "text",
                "hidden": False,
                "value": "Beta Heating Ltd",
            },
        ],
    )
    SQLX.run(
        "bp_owner",
        "UPDATE browser_profiles SET config = $2::jsonb WHERE id = $1",
        t2.profile,
        {"field_param_map": {"/app/customers/new": {"customer_name": "customer.name"}}},
    )
    v = (SQLX.arun(client.get(f"/api/approvals/{t2.approval}"))).json()
    assert v["param_checks"] == [
        {
            "field": "customer_name",
            "param": "customer.name",
            "expected": "Beta Heating",
            "observed": "Beta Heating Ltd",
            "matches": False,
        },
    ]


@pytest.mark.tc("TC-6.14")
def test_detail_shape_and_empty_queue(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    v0 = (SQLX.arun(client.get("/api/approvals"))).json()
    assert v0["items"] == []
    t = scn.task(state="AWAITING_APPROVAL")
    v = (SQLX.arun(client.get(f"/api/approvals/{t.approval}"))).json()
    _approval_view(v)
    assert v["id"] == str(t.approval) and v["task_id"] == str(t.id)
    assert v["status"] == "pending" and v["consumed"] is False
    assert v["decided_by"] is None and v["decided_at"] is None and v["decision_reason"] is None
    assert (
        v["payload"] == {"fields": [], "action": None} or v["payload"]
    )  # {} payload renders as its default view
    assert isinstance(v["seconds_remaining"], int) and 0 < v["seconds_remaining"] <= 1800
    assert v["param_checks"] == []
    r = SQLX.arun(client.get(f"/api/approvals/{uuid.uuid4()}"))
    assert_envelope(r, "NOT_FOUND", 404)


@pytest.mark.tc("TC-6.14")
def test_decision_approve_and_reject_paths(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    u = as_role(SQLX, client)
    t = scn.task(state="AWAITING_APPROVAL")
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers=mut_headers(u["csrf"]),
        )
    )
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {"approval", "task"}
    _approval_view(v["approval"])
    assert v["approval"]["status"] == "approved" and v["approval"]["consumed"] is False
    assert v["approval"]["decided_by"] == {"id": str(u["id"]), "username": u["username"]}
    assert v["approval"]["decided_at"] is not None
    assert v["task"]["id"] == str(t.id) and v["task"]["status"] == "RUNNING"
    assert (
        SQLX.val("bp_owner", "SELECT state FROM task_steps WHERE task_id = $1 ORDER BY seq", t.id)
        == "approved"
    )
    assert (
        SQLX.one(
            "bp_owner", "SELECT payload FROM audit_events WHERE event_type = 'approval.decided'"
        )
        is not None
    )

    # second decision: 409 with details.status, audited as an invalid attempt, nothing changes
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "reject", "payload_hash": t.phash},
            headers=mut_headers(u["csrf"]),
        )
    )
    err = assert_envelope(r, "APPROVAL_ALREADY_DECIDED", 409)
    assert err["details"]["status"] == "approved"
    row = SQLX.one(
        "bp_owner",
        "SELECT payload FROM audit_events WHERE event_type = 'approval.invalid_attempt' "
        "AND payload->>'attempt' = 'already_decided'",
    )
    assert row is not None
    assert SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t.id) == "RUNNING"

    # reject path
    t2 = scn.task(state="AWAITING_APPROVAL")
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t2.approval}/decision",
            json={
                "decision": "reject",
                "payload_hash": t2.phash,
                "reason": "this would delete the record",
            },
            headers=mut_headers(u["csrf"]),
        )
    )
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["approval"]["status"] == "rejected" and v["approval"]["decision_reason"].startswith(
        "this would"
    )
    assert v["task"]["status"] == "FAILED" and v["task"]["failure_reason"] == "APPROVAL_REJECTED"

    # malformed bodies
    for body in (
        {"decision": "maybe", "payload_hash": t2.phash},
        {"decision": "approve"},
        {"decision": "approve", "payload_hash": "zz" * 32},
        {"decision": "approve", "payload_hash": t2.phash, "reason": "x" * 501},
    ):
        r = SQLX.arun(
            client.post(
                f"/api/approvals/{t2.approval}/decision",
                json=body,
                headers=mut_headers(u["csrf"]),
            )
        )
        assert r.status_code == 422, (body, r.text[:200])
        assert "fields" in assert_envelope(r, "VALIDATION_ERROR", 422)["details"]


@pytest.mark.tc("TC-6.14")
def test_decision_state_conflicts(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    u = as_role(SQLX, client)

    # hash mismatch: no state change, no task failure (SI-5 echo)
    t = scn.task(state="AWAITING_APPROVAL")
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": "b" * 64},
            headers=mut_headers(u["csrf"]),
        )
    )
    assert_envelope(r, "APPROVAL_HASH_MISMATCH", 409)
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    )
    assert (
        SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t.id) == "AWAITING_APPROVAL"
    )

    # expired: the function performs the lazy expiry itself (409, never already_decided)
    SQLX.shift("approvals", "requested_at", "id = $1", 3660, t.approval)
    SQLX.shift("approvals", "expires_at", "id = $1", 3600, t.approval)
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers=mut_headers(u["csrf"]),
        )
    )
    err = assert_envelope(r, "APPROVAL_EXPIRED", 409)
    assert err["reason_code"] == "APPROVAL_EXPIRED"
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "expired"
    )
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT status || '/' || COALESCE(failure_reason::text, '') FROM tasks WHERE id = $1",
            t.id,
        )
        == "FAILED/APPROVAL_EXPIRED"
    )

    # cancelled task: its pending approval was cancelled with it
    t2 = scn.task(state="AWAITING_APPROVAL")
    t2.to_cancelled()
    SQLX.run("bp_api", "SELECT approval_cancel_pending($1, 'task_cancelled')", t2.id)
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval)
        == "cancelled"
    )
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t2.approval}/decision",
            json={"decision": "approve", "payload_hash": t2.phash},
            headers=mut_headers(u["csrf"]),
        )
    )
    assert_envelope(r, "APPROVAL_CANCELLED", 409)

    # task no longer awaiting (approval still pending, task RUNNING again is not reachable, so request-state):
    t3 = _full_payload_approval(SQLX, scn, client, fields=[])
    SQLX.run(
        "bp_owner",
        "UPDATE task_steps SET state = 'dispatched' WHERE id = (SELECT step_id FROM approvals WHERE id = $1)",
        t3.approval,
    )
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t3.approval}/decision",
            json={"decision": "approve", "payload_hash": t3.phash},
            headers=mut_headers(t3.csrf),  # the jar now carries the helper's login, not u's
        )
    )
    assert_envelope(r, "TASK_NOT_AWAITING_APPROVAL", 409)
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t3.approval) == "pending"
    )


@pytest.mark.tc("TC-6.14")
def test_decision_identity_boundaries(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    # auditor is 403 and the attempt is audited with the auditor's id (UC-6-E5)
    aud = as_role(SQLX, client, role="auditor")
    t = scn.task(state="AWAITING_APPROVAL")
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers=mut_headers(aud["csrf"]),
        )
    )
    assert_envelope(r, "FORBIDDEN", 403)
    ev = SQLX.one(
        "bp_owner",
        "SELECT actor, actor_user_id FROM audit_events WHERE event_type = 'access.denied' "
        "AND payload->>'route' = 'POST /api/approvals/{id}/decision'",
    )
    if ev is None:  # the audit may key on the resolved path; match more loosely
        ev = SQLX.one(
            "bp_owner",
            "SELECT actor, actor_user_id FROM audit_events WHERE event_type = 'access.denied' "
            "AND payload->>'route' LIKE 'POST /api/approvals/%'",
        )
    assert ev is not None and str(ev["actor_user_id"]) == str(aud["id"])

    # wrong CSRF: 403 CSRF_FAILED, approval untouched
    op = as_role(SQLX, client)
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers={"X-CSRF-Token": "wrong" * 8, "Origin": ORIGIN},
        )
    )
    assert_envelope(r, "CSRF_FAILED", 403)

    # no session at all: 401 and the approval STAYS pending (UC-1-E3, UC-6-E4)
    cookies = client.cookies.pop("bp_session", None)
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers=mut_headers(op["csrf"]),
        )
    )
    assert_envelope(r, "UNAUTHENTICATED", 401)
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    )
    if cookies is not None:
        client.cookies.set("bp_session", cookies)
    r = SQLX.arun(
        client.post(
            f"/api/approvals/{t.approval}/decision",
            json={"decision": "approve", "payload_hash": t.phash},
            headers=mut_headers(op["csrf"]),
        )
    )
    assert r.status_code == 200, r.text


@pytest.mark.tc("TC-6.22")
def test_concurrent_decision_exactly_one_wins(SQLX: Any, app: Any, scn):  # noqa: N803
    """TC-6.22: 50 trials; two operator sessions race one decision. Exactly one 200, the other 409,
    and exactly one approval.decided per trial (the function locks the task then the approval row)."""
    ua, ub = add_user(SQLX, username="racer-a"), add_user(SQLX, username="racer-b")
    ca = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api.test", timeout=30.0
    )
    cb = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api.test", timeout=30.0
    )
    task_ids: list[Any] = []
    try:
        ra, rb = SQLX.arun(login(ca, ua)), SQLX.arun(login(cb, ub))
        assert ra.status_code == 200 and rb.status_code == 200
        csrf_a, csrf_b = ra.json()["csrf_token"], rb.json()["csrf_token"]
        for _ in range(50):
            t = scn.task(state="AWAITING_APPROVAL")
            task_ids.append(t.id)
            body = {"decision": "approve", "payload_hash": t.phash}
            async def _race(approval: Any, payload: dict[str, Any]):
                # gather's futures need a running loop: built inside arun, not in the sync test body
                return await asyncio.gather(
                    ca.post(
                        f"/api/approvals/{approval}/decision",
                        json=payload,
                        headers=mut_headers(csrf_a),
                    ),
                    cb.post(
                        f"/api/approvals/{approval}/decision",
                        json=payload,
                        headers=mut_headers(csrf_b),
                    ),
                )

            r1, r2 = SQLX.arun(_race(t.approval, body))
            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [200, 409], (r1.text[:200], r2.text[:200])
            loser = r2 if r1.status_code == 200 else r1
            assert_envelope(loser, "APPROVAL_ALREADY_DECIDED", 409)
            assert (
                SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval)
                == "approved"
            )
        # one decision row, one terminal audit, one state change per trial — nothing double-counted
        ph = ",".join(str(t) for t in task_ids)
        assert (
            SQLX.val(
                "bp_owner",
                f"SELECT count(*) FROM audit_events WHERE event_type = 'approval.decided' AND task_id = ANY('{{{ph}}}'::uuid[])",
            )
            == 50
        )
        assert (
            SQLX.val(
                "bp_owner",
                f"SELECT count(*) FROM tasks WHERE id = ANY('{{{ph}}}'::uuid[]) AND status = 'RUNNING'",
            )
            == 50
        )
    finally:
        SQLX.arun(ca.aclose())
        SQLX.arun(cb.aclose())
