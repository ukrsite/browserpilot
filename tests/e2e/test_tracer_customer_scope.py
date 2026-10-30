"""Slice 1 tracer: customer-scope task end to end (plan S1 done-when a, b, c, e, f, g).

Written RED first. Everything the stack must provide is reached through fixtures that
S1 implements in ``tests/fixtures/plugins/base.py`` (BASE: reset, owner restore per
QA 2.4, users, sessions O/A, ``browser_profiles`` row ``mock_business_app`` inserted
as owner).

Fixture contract (implementation must supply; names are the contract):
  edge_url            str  ``http://127.0.0.1:<port>`` of the edge service. Read from env
                           BP_EDGE_SERVICE (default ``tracer-edge:8080``, ``<service>:<port>``),
                           host port resolved with
                           ``docker compose -p $COMPOSE_PROJECT_NAME port <service> <port>``.
  anon_client         httpx.Client, base_url=edge_url, no cookies, Origin header preset.
  operator_client     httpx.Client, base_url=edge_url, logged in as olivia (session O),
                      Origin preset, attribute ``csrf_token``; X-CSRF-Token NOT preset.
  sqlx                factory ``sqlx(role) -> run(sql, params=None) -> list[dict]`` for
                      roles ``owner`` / ``bp_orch`` / ``bp_api``; a failing statement raises
                      an exception carrying ``.sqlstate``.
  mock_verify         ``mock_verify(path) -> httpx.Response`` against mock-verify with its key.
  verify_audit_chain  ``() -> int``: exit code of ``bp-admin verify-audit-chain``.
  load_script         ``load_script(name)`` loads ``tests/fixtures/scripts/<name>.json``
                      into the scripted provider (SP:CUST equivalent: Beta Heating, scope customer).
"""
from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.e2e

PROFILE = "mock_business_app"
INSTRUCTION = "Create customer Beta Heating"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
BETA = "/verify/v1/customers?name=Beta%20Heating"


def _csrf(client):
    return {"X-CSRF-Token": client.csrf_token}


def _count(sqlx, table):
    return sqlx("owner")(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def _submit(client):
    r = client.post(
        "/api/tasks",
        json={"instruction": INSTRUCTION, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _wait_task(client, task_id, want, timeout=120):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = client.get(f"/api/tasks/{task_id}").json()
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.5)
    raise AssertionError(f"timeout waiting for {want}; last={last}")


def _pending_approval(client, task_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        if items:
            return items[0]
        time.sleep(0.5)
    raise AssertionError("no pending approval appeared")


def test_customer_scope_succeeds(operator_client, sqlx, mock_verify, verify_audit_chain, load_script):
    load_script("tracer_customer")
    assert mock_verify(BETA).json()["count"] == 0
    task_id = _submit(operator_client)
    _wait_task(operator_client, task_id, {"AWAITING_APPROVAL"})
    appr = _pending_approval(operator_client, task_id)
    d = operator_client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(operator_client),
    )
    assert d.status_code == 200, d.text
    final = _wait_task(operator_client, task_id, {"SUCCEEDED"}, timeout=120)
    assert final["status"] == "SUCCEEDED", final

    reports = sqlx("owner")(
        "SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id]
    )
    assert len(reports) == 1
    assert reports[0]["overall"] == "pass"
    by_name = {c["check"]: c["status"] for c in reports[0]["checks"]}
    for name in ("exists_unique", "id_matches_created", "created_in_window"):
        assert by_name.get(name) == "pass", by_name
    assert mock_verify(BETA).json()["count"] == 1
    assert verify_audit_chain() == 0


def test_customer_scope_reject(operator_client, sqlx, mock_verify, load_script):
    load_script("tracer_customer")
    before = mock_verify(BETA).json()["count"]
    task_id = _submit(operator_client)
    _wait_task(operator_client, task_id, {"AWAITING_APPROVAL"})
    appr = _pending_approval(operator_client, task_id)
    d = operator_client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "reject", "payload_hash": appr["payload_hash"]},
        headers=_csrf(operator_client),
    )
    assert d.status_code == 200, d.text
    final = _wait_task(operator_client, task_id, {"FAILED"})
    assert final["status"] == "FAILED"
    assert final["failure_reason"] == "APPROVAL_REJECTED"
    assert mock_verify(BETA).json()["count"] == before


def test_orch_role_cannot_approve(operator_client, sqlx, load_script):
    load_script("tracer_customer")
    task_id = _submit(operator_client)
    _wait_task(operator_client, task_id, {"AWAITING_APPROVAL"})
    _pending_approval(operator_client, task_id)
    with pytest.raises(Exception) as exc:
        sqlx("bp_orch")("UPDATE approvals SET status = 'approved'")
    assert getattr(exc.value, "sqlstate", None) == "42501"
    assert _count(sqlx, "approvals WHERE status = 'approved'") == 0


def test_unauthenticated_task_post_is_401(anon_client, sqlx):
    before = _count(sqlx, "tasks")
    r = anon_client.post("/api/tasks", json={"instruction": INSTRUCTION, "target_profile": PROFILE})
    assert r.status_code == 401
    assert _count(sqlx, "tasks") == before


def test_missing_csrf_header_is_403(operator_client, sqlx):
    before = _count(sqlx, "tasks")
    r = operator_client.post("/api/tasks", json={"instruction": INSTRUCTION, "target_profile": PROFILE})
    assert r.status_code == 403
    assert _count(sqlx, "tasks") == before


def test_oversized_body_is_413(operator_client, sqlx):
    before = _count(sqlx, "tasks")
    body = b"x" * 65537
    r = operator_client.post(
        "/api/tasks", content=body, headers={**_csrf(operator_client), "Content-Type": "application/json"}
    )
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert _count(sqlx, "tasks") == before


def test_unknown_field_is_422(operator_client, sqlx):
    before = _count(sqlx, "tasks")
    r = operator_client.post(
        "/api/tasks",
        json={"instruction": INSTRUCTION, "target_profile": PROFILE, "extra": 1},
        headers=_csrf(operator_client),
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert _count(sqlx, "tasks") == before
