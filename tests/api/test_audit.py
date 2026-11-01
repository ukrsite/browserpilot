# ruff: noqa: E501
"""Audit list + export routes (API contracts 6.1, 6.2, §2.5; TC-21.4 / 21.5 / 21.6 / 21.7 / 21.9)."""

from __future__ import annotations

import time
import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import as_role, assert_envelope
from tests.fixtures.plugins.tc_marker import soft_budget

pytestmark = pytest.mark.db

AUDIT_KEYS = {
    "id",
    "chain_id",
    "task_id",
    "step_id",
    "seq",
    "actor",
    "actor_user",
    "event_type",
    "payload",
    "prev_hash",
    "hash",
    "created_at",
}


def _event_shape(ev: dict[str, Any]) -> None:
    assert set(ev) == AUDIT_KEYS, sorted(ev)
    assert isinstance(ev["id"], int) and isinstance(ev["seq"], int)
    assert ev["actor"] in {"user", "agent", "worker", "verifier", "system"}
    for f in ("prev_hash", "hash"):
        assert (
            isinstance(ev[f], str)
            and len(ev[f]) == 64
            and all(c in "0123456789abcdef" for c in ev[f])
        )
    assert ev["actor_user"] is None or set(ev["actor_user"]) == {"id", "username"}


@pytest.mark.tc("TC-21.4")
def test_filters_ordering_and_rejections(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t = scn.task(state="SUCCEEDED")
    scn.task(state="RUNNING")

    r = SQLX.arun(client.get("/api/audit"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {"items", "next_cursor"}
    for ev in v["items"]:
        _event_shape(ev)
    # unfiltered: global insertion order
    assert [i["id"] for i in v["items"]] == sorted(i["id"] for i in v["items"])

    # with task_id: per-chain seq ascending
    r = SQLX.arun(client.get("/api/audit", params={"task_id": t.id}))
    evs = r.json()["items"]
    assert evs and [i["seq"] for i in evs] == sorted(i["seq"] for i in evs)
    assert all(i["chain_id"] == str(t.id) and i["task_id"] == str(t.id) for i in evs)

    # combinable filters
    r = SQLX.arun(
        client.get("/api/audit", params={"event_type": ["task.created", "task.state_changed"]})
    )
    assert {i["event_type"] for i in r.json()["items"]} <= {"task.created", "task.state_changed"}
    assert any(i["task_id"] == str(t.id) for i in r.json()["items"])
    r = SQLX.arun(client.get("/api/audit", params={"actor": "system"}))
    assert all(i["actor"] == "system" for i in r.json()["items"])
    now = time.time()
    frm = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 3600))
    r = SQLX.arun(client.get("/api/audit", params={"from": frm}))
    assert len(r.json()["items"]) >= 1
    to_old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 7200))
    assert (SQLX.arun(client.get("/api/audit", params={"to": to_old}))).json()["items"] == []

    # cursor paging over the same selection never repeats or skips
    all_ids = [
        i["id"]
        for i in (SQLX.arun(client.get("/api/audit", params={"limit": 100}))).json()["items"]
    ]
    seen: list[int] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 7}
        if cursor:
            params["cursor"] = cursor
        page = (SQLX.arun(client.get("/api/audit", params=params))).json()
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == all_ids

    # invalid values -> 422 with details.fields (TC-21.4)
    for bad in (
        {"actor": "not_a_role"},
        {"event_type": "not.event"},
        {"from": "yesterday"},
        {
            "from": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "to": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 10)),
        },
        {"task_id": "not-a-uuid"},
        {"limit": "0"},
        {"limit": "100001"},
        {"cursor": "!!!not-base64!!!"},
    ):
        r = SQLX.arun(client.get("/api/audit", params=bad))
        assert r.status_code == 422, (bad, r.text[:200])
        assert "fields" in assert_envelope(r, "VALIDATION_ERROR", 422)["details"]


@pytest.mark.tc("TC-21.5")
def test_audit_routes_require_auth(SQLX: Any, client: httpx.AsyncClient):  # noqa: ARG001
    client.cookies.clear()
    for path in ("/api/audit", "/api/audit/export"):
        r = SQLX.arun(client.get(path))
        assert_envelope(r, "UNAUTHENTICATED", 401)


@pytest.mark.tc("TC-21.7")
def test_filter_matching_nothing_is_empty_everywhere(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    lonely = uuid.uuid4()
    assert (SQLX.arun(client.get("/api/audit", params={"task_id": lonely}))).json()["items"] == []
    r = SQLX.arun(client.get("/api/audit/export", params={"task_id": lonely}))
    assert r.status_code == 200, r.text[:200]
    assert r.json() == []
    assert r.headers["x-total-events"] == "0"


@pytest.mark.tc("TC-21.9")
def test_export_stream_fields_and_offline_recompute(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t = scn.task(state="RUNNING")
    t.to_awaiting()
    before = SQLX.val(
        "bp_owner",
        "SELECT count(*) FROM audit_events WHERE event_type = 'audit.exported'",
    )
    r = SQLX.arun(client.get("/api/audit/export", params={"task_id": t.id}))
    assert r.status_code == 200, r.text[:200]
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["content-disposition"].startswith('attachment; filename="audit-')
    assert r.headers["content-disposition"].endswith('.json"')
    arr = r.json()
    assert arr, "export of a busy task chain is empty"
    assert int(r.headers["x-total-events"]) == len(arr)
    assert [i["seq"] for i in arr] == list(range(1, len(arr) + 1))
    for ev in arr:
        _event_shape(ev)

    # the export is audited BEFORE streaming starts (system chain)
    after = SQLX.val(
        "bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'audit.exported'"
    )
    assert after == before + 1

    # offline recompute matches the stored chain (SI-24): every event's hash from prev_hash + canonical tuple
    rows = SQLX.run(
        "bp_owner",
        "SELECT encode(sha256(prev_hash || convert_to(jsonb_build_array(chain_id, seq, task_id, step_id, "
        "actor::text, event_type::text, actor_user_id, payload, "
        "to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"'))::text, 'UTF8')), 'hex') "
        "= encode(hash, 'hex') AS ok FROM audit_events WHERE chain_id = $1 ORDER BY seq",
        t.id,
    )
    assert rows and all(r["ok"] for r in rows)
    # genesis links to all-zero, later links to the previous hash
    assert arr[0]["prev_hash"] == "0" * 64
    assert all(b["prev_hash"] == a["hash"] for a, b in zip(arr, arr[1:], strict=False))

    # the verify-chain route does not exist (TC-13.8 / TC-21.9): 404 or 405, never a 2xx/5xx
    r = SQLX.arun(client.get("/api/audit/verify-chain"))
    assert r.status_code in (404, 405), r.status_code


@pytest.mark.tc("TC-21.6")
def test_export_50k_streamed_without_cap(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    as_role(SQLX, client)
    chain = uuid.uuid4()
    # owner-side fixture via audit_write (audit_append has no policy row for bp_owner)
    SQLX.run(
        "bp_owner",
        "SELECT public.audit_write($1, NULL, NULL, 'system'::actor_type, "
        "'task.duplicate_suppressed'::audit_event_type, jsonb_build_object('seed', g), NULL) "
        "FROM generate_series(1, 50000) g",
        chain,
    )
    t0 = time.monotonic()
    r = SQLX.arun(
        client.get("/api/audit/export", params={"event_type": "task.duplicate_suppressed"})
    )
    elapsed = time.monotonic() - t0
    assert r.status_code == 200, r.text[:200]
    total = int(r.headers["x-total-events"])
    arr = r.json()
    assert len(arr) == total and total >= 50000, (total, len(arr))
    # a truncated download is detectable purely from the count vs the header
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE chain_id = $1", chain)
        == 50000
    )
    seeded = [i for i in arr if i["chain_id"] == str(chain)]
    assert len(seeded) == 50000
    assert seeded[0]["seq"] == 1 and seeded[-1]["seq"] == 50000
    assert seeded[-1]["payload"] == {"seed": 50000}
    soft_budget("TC-21.6", "export-under-60s", elapsed, 60.0)
