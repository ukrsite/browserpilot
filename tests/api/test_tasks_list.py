# ruff: noqa: E501
"""GET /api/tasks: filters, ordering, cursor pagination (API contracts 4.2, TC-19.4)."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from tests.api.conftest import as_role, assert_envelope

pytestmark = pytest.mark.db


@pytest.mark.tc("TC-19.4")
def test_filters_order_and_cursor(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    # one task in each of several states, plus flags, via the scenario's real-role transitions
    t_pending = scn.task()
    t_running = scn.task(state="RUNNING")
    t_ok = scn.task(state="SUCCEEDED")
    t_partial = scn.task(state="FAILED")
    SQLX.run(
        "bp_orch",
        "UPDATE tasks SET created_records = $2::jsonb WHERE id = $1",
        t_partial.id,
        json.dumps([{"kind": "customer", "record_id": "77"}]),
    )
    t_review = scn.task(state="RUNNING")
    SQLX.run(
        "bp_orch",
        "UPDATE tasks SET needs_operator_review = true, needs_review_reason = 'stuck' WHERE id = $1",
        t_review.id,
    )

    def ids(resp: httpx.Response) -> set[str]:
        return {i["id"] for i in resp.json()["items"]}

    r = SQLX.arun(client.get("/api/tasks", params={"status": "PENDING"}))
    assert r.status_code == 200
    assert str(t_pending.id) in ids(r)
    assert str(t_running.id) not in ids(r)
    r = SQLX.arun(client.get("/api/tasks", params=[("status", "PENDING"), ("status", "SUCCEEDED")]))
    assert {str(t_pending.id), str(t_ok.id)} <= ids(r)
    r = SQLX.arun(client.get("/api/tasks", params={"partially_completed": "true"}))
    assert ids(r) == {str(t_partial.id)}
    r = SQLX.arun(client.get("/api/tasks", params={"needs_operator_review": "true"}))
    assert ids(r) == {str(t_review.id)}
    r = SQLX.arun(client.get("/api/tasks", params={"profile": t_running.profile}))
    assert ids(r) == {str(t_running.id)}
    r = SQLX.arun(client.get("/api/tasks", params={"created_by": str(t_pending.user.id)}))
    assert str(t_pending.id) in ids(r)

    # invalid filter values -> 422 with fields
    for bad in (
        {"status": "NOT_A_STATE"},
        {"created_by": "not-a-uuid"},
        {"partially_completed": "maybe"},
        {"limit": "0"},
        {"limit": "201"},
    ):
        r = SQLX.arun(client.get("/api/tasks", params=bad))
        assert r.status_code == 422, (bad, r.text[:150])
        assert "fields" in assert_envelope(r, "VALIDATION_ERROR", 422)["details"]

    # created_at desc, id desc ordering: newest first among same-instant rows is stable and paged
    all_ids = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        r = SQLX.arun(client.get("/api/tasks", params=params))
        assert r.status_code == 200
        page = r.json()
        all_ids += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(all_ids) == 5 and len(set(all_ids)) == 5
    # no gaps or repeats across pages and the full query agree
    r = SQLX.arun(client.get("/api/tasks", params={"limit": 100}))
    assert [i["id"] for i in r.json()["items"]] == all_ids
    # items are newest first, matching the owner-side order exactly
    expect = [
        str(r["id"])
        for r in SQLX.run("bp_owner", "SELECT id FROM tasks ORDER BY created_at DESC, id DESC")
    ]
    assert all_ids == expect
    # tampered cursor
    r = SQLX.arun(client.get("/api/tasks", params={"cursor": "!!!not-base64!!!"}))
    assert r.status_code == 422
    r = SQLX.arun(
        client.get("/api/tasks", params={"cursor": base64.b64encode(b"garbage").decode()})
    )
    assert r.status_code == 422
