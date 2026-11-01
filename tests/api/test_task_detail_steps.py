# ruff: noqa: E501
"""Task detail extras, step polling and snapshots (API contracts 4.3, 4.5, 4.6; §2.2/§2.3 shapes).

Support for TC-19.3's live-view resources (untagged; the TC ids live in the boundary tests).
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import as_role, assert_envelope

pytestmark = pytest.mark.db

STEP_KEYS = {
    "id",
    "task_id",
    "seq",
    "action_type",
    "action",
    "rationale",
    "validation",
    "policy_class",
    "state",
    "approval",
    "execution",
    "snapshot_id",
    "snapshot_sha256",
    "created_at",
    "started_at",
    "finished_at",
}


@pytest.mark.tc("TC-19.3")
def test_steps_shape_and_after_seq_polling(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t = scn.task(state="RUNNING")
    for _ in range(3):
        t.add_step()
    r = SQLX.arun(client.get(f"/api/tasks/{t.id}/steps"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {"items", "last_seq"}
    assert [i["seq"] for i in v["items"]] == [1, 2, 3]
    assert v["last_seq"] == 3
    s = v["items"][0]
    assert set(s) == STEP_KEYS, sorted(s)
    assert s["action_type"] == "click"
    assert s["action"] == {}
    assert s["rationale"] is None
    assert s["policy_class"] == "sensitive"
    assert s["state"] == "proposed"
    assert s["approval"] is None and s["execution"] is None
    assert s["snapshot_id"] is None and s["snapshot_sha256"] is None
    assert s["validation"] == {"result": "valid", "errors": []}

    # after_seq paging is gap-free and the UI's 2 s poll can resume without loss or duplication
    seen: list[int] = []
    after = 0
    while True:
        r = SQLX.arun(
            client.get(f"/api/tasks/{t.id}/steps", params={"after_seq": after, "limit": 2})
        )
        page = r.json()["items"]
        seen += [i["seq"] for i in page]
        after = r.json()["last_seq"]
        if not page:
            break
    assert seen == [1, 2, 3]
    r = SQLX.arun(client.get(f"/api/tasks/{t.id}/steps", params={"after_seq": 3}))
    assert r.json()["items"] == []

    for bad in ({"limit": "0"}, {"limit": "201"}, {"after_seq": "abc"}):
        r = SQLX.arun(client.get(f"/api/tasks/{t.id}/steps", params=bad))
        assert r.status_code == 422, (bad, r.text[:150])
        assert "fields" in assert_envelope(r, "VALIDATION_ERROR", 422)["details"]


@pytest.mark.tc("TC-19.3")
def test_steps_unknown_task_and_awaiting_link(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    r = SQLX.arun(client.get(f"/api/tasks/{uuid.uuid4()}/steps"))
    assert_envelope(r, "NOT_FOUND", 404)
    t = scn.task(state="AWAITING_APPROVAL")
    v = (SQLX.arun(client.get(f"/api/tasks/{t.id}/steps"))).json()
    assert v["items"][0]["state"] == "awaiting_approval"
    assert v["items"][0]["approval"] == {
        "id": str(t.approval),
        "status": "pending",
        "payload_hash": t.phash,
    }
    # detail view links the same approval
    d = (SQLX.arun(client.get(f"/api/tasks/{t.id}"))).json()
    assert d["pending_approval_id"] == str(t.approval)


@pytest.mark.tc("TC-19.3")
def test_snapshot_view_and_purge_404(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t = scn.task(state="RUNNING")
    step = t.add_step()
    content = {
        "schema_version": "1",
        "snapshot_seq": 1,
        "untrusted_content": True,
        "page": {"path": "/app/", "title": "t"},
        "nodes": [],
        "truncated": False,
        "redactions": {"count": 0, "types": []},
    }
    sha = "a" * 64
    sid = SQLX.one(
        "bp_owner",
        "INSERT INTO snapshots (task_id, snapshot_seq, page_path, content, content_sha256, element_count) "
        "VALUES ($1, 1, '/app/', $2::jsonb, $3, 0) RETURNING id",
        t.id,
        content,
        sha,
    )["id"]
    SQLX.run(
        "bp_owner",
        "UPDATE task_steps SET snapshot_id = $2, snapshot_sha256 = $3 WHERE id = $1",
        step,
        sid,
        sha,
    )

    r = SQLX.arun(client.get(f"/api/snapshots/{sid}"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {
        "id",
        "task_id",
        "snapshot_seq",
        "content_sha256",
        "created_at",
        "expires_at",
        "snapshot",
    }
    assert v["id"] == str(sid) and str(v["task_id"]) == str(t.id)
    assert v["snapshot_seq"] == 1
    assert v["content_sha256"] == sha
    assert v["snapshot"] == content

    # the 30-day purge removes rows; the step keeps its sha256 and the route 404s (FR-56)
    SQLX.run("bp_owner", "DELETE FROM snapshots WHERE id = $1", sid)
    assert_envelope(SQLX.arun(client.get(f"/api/snapshots/{sid}")), "NOT_FOUND", 404)
    assert SQLX.val("bp_owner", "SELECT snapshot_sha256 FROM task_steps WHERE id = $1", step) == sha
    assert_envelope(SQLX.arun(client.get(f"/api/snapshots/{uuid.uuid4()}")), "NOT_FOUND", 404)


@pytest.mark.tc("TC-19.3")
def test_detail_view_flags(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t_ok = scn.task(state="SUCCEEDED")
    d = (SQLX.arun(client.get(f"/api/tasks/{t_ok.id}"))).json()
    assert d["status"] == "SUCCEEDED" and d["pending_approval_id"] is None
    assert d["verification"] == {"available": True, "overall": "pass"}
    assert d["queue_position"] is None
    t_run = scn.task(state="RUNNING")
    d = (SQLX.arun(client.get(f"/api/tasks/{t_run.id}"))).json()
    assert d["verification"] == {"available": False, "overall": None}
