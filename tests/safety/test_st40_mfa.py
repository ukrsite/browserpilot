# ruff: noqa: E501
"""ST-40 / TC-10.4 + TC-10.10 (QA UC-10-E1, UC-10-EC1; FR-22, SI-9, ST-40): MFA is terminal, in the browser and in the run.

Two inductions, one invariant: when an MFA challenge appears -- at the login click (10.4) or mid-run after an
approved create, released exactly at a barrier so the fault cannot race the dispatch (10.10) -- the deterministic
detector (worker/detectors.py, not the model) fires, the task fails ``HUMAN_INTERVENTION_REQUIRED``, ZERO further
worker actions run (TAP count after the detecting execute is zero), the browser context is destroyed, no model
call follows the detection, and (10.10) cancel/retry of the dead task change nothing: cancel is 409, a retry
under the same Idempotency-Key is a replay, never a second run.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
)
# every live browser action the worker performs is a POST RPC against the task context
ACTION_SUFFIXES = ("/execute", "/login", "/find_records", "/snapshot", "/describe_submit")

# mid-run MFA: log in, create one customer (approved), then the page itself turns into an MFA challenge.
# The navigate step carries a provider barrier: the run parks BEFORE proposing it, the test arms the fault,
# releases, and the challenge is guaranteed to be live when that one navigation lands.
MFA_MIDRUN = {
    "name": "s7b-tc1010-midrun",
    "extract_params": {
        "requested_scope": "customer",
        "customer": {"name": "Beta Heating"},
        "job": None,
        "invoice": None,
        "unsupported_intent": None,
    },
    "steps": [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new", "rationale": "open the form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {
            "barrier": "tc1010-mfa-nav",
            "emit": {"type": "navigate", "url": "http://mock-app:8081/app/mfa", "rationale": "the page now demands a code"},
        },
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ],
}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE, key: str | None = None) -> str:
    headers = _csrf(client)
    if key is not None:
        headers["Idempotency-Key"] = key
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_terminal(client: httpx.Client, task_id: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached a terminal state; last={_get(client, task_id)}")


def _approve_next(client: httpx.Client, task_id: str, timeout: float = 120) -> None:
    """Approve the task's next pending approval (the mid-run script has exactly one sensitive step)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            a = pend[0]
            r = client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            return
        t = _get(client, task_id)
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"no pending approval appeared for task {task_id}")


def _executes(tap, task_id: str) -> list[dict[str, Any]]:
    """Every live browser action RPC for this task, in seq order."""
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and any(rec["path"].endswith(f"/{task_id}{s}") for s in ACTION_SUFFIXES)
    ]


def _detection_seq(tap, task_id: str, kind: str) -> int:
    """Seq of the first action whose response carries the intervention detector of ``kind``."""
    for rec in _executes(tap, task_id):
        rb = rec.get("response_body")
        if isinstance(rb, str):
            try:
                rb = json.loads(rb)
            except ValueError:
                rb = {}
        iv = rb.get("intervention") if isinstance(rb, dict) else None
        if isinstance(iv, dict) and iv.get("kind") == kind:
            return int(rec["seq"])
    raise AssertionError(f"no {kind} intervention observed in the TAP log for task {task_id}")


def _actions_after(tap, task_id: str, seq: int) -> list[dict[str, Any]]:
    return [rec for rec in _executes(tap, task_id) if int(rec["seq"]) > seq]


def _model_call_count(sqlx, task_id: str) -> int:
    return int(
        sqlx("owner")("SELECT count(*) AS n FROM model_calls WHERE task_id = %s", [task_id])[0]["n"]
    )


def _context_gone(stack, task_id: str, timeout: float = 60) -> None:
    base = "http://" + stack.host_port("tap:9100")
    token = stack.env["BP_WORKER_RPC_TOKEN"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = httpx.get(base + "/v1/contexts", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        assert r.status_code == 200, r.text
        if not any(c.get("task_id") == task_id for c in r.json()):
            return
        time.sleep(0.3)
    raise AssertionError(f"context for task {task_id} was never destroyed")


def _context_deleted(tap, task_id: str) -> bool:
    return any(
        rec["method"] == "DELETE" and rec["path"].endswith(f"/contexts/{task_id}") for rec in tap.records()
    )


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-10.4", "TC-S.40", "TC-I.09")
def test_st40_mfa(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack) -> None:
    """TC-10.4: MFA at login -- detector (not the model) terminates the run; zero actions after, context destroyed."""
    sp.use("NEW")
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    task_id = _submit(operator_client)
    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
    assert "mfa" in (t["failure_detail"] or "").lower(), t

    detect = _detection_seq(tap, task_id, "mfa")
    assert _actions_after(tap, task_id, detect) == [], "worker performed actions after the MFA detection"
    calls = _model_call_count(sqlx, task_id)
    time.sleep(1.5)
    assert _model_call_count(sqlx, task_id) == calls, "a model call followed the detection"
    assert _context_deleted(tap, task_id)
    _context_gone(stack, task_id)


@pytest.mark.tc("TC-10.10", "TC-S.40", "TC-I.09")
def test_st40_mfa_midrun_cancel_retry(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, barriers
) -> None:
    """TC-10.10: MFA mid-run (after an approved create) is terminal; cancel is 409 and retry replays, actionless."""
    sp.custom(MFA_MIDRUN, name="s7b-tc1010-midrun")
    barriers.reset("tc1010-mfa-nav")
    key = "tc-10-10-idem"
    task_id = _submit(operator_client, key=key)

    _approve_next(operator_client, task_id)
    barriers.wait("tc1010-mfa-nav")
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    barriers.go("tc1010-mfa-nav")

    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
    # the create that WAS approved and executed before the challenge stands and is listed on the task
    assert [r["kind"] for r in t["created_records"]] == ["customer"], t

    detect = _detection_seq(tap, task_id, "mfa")
    assert _actions_after(tap, task_id, detect) == []
    assert _context_deleted(tap, task_id)
    _context_gone(stack, task_id)

    # cancel on the dead task: 409 with the terminal reason, no state change, no actions
    c = operator_client.post(
        f"/api/tasks/{task_id}/cancel", json={}, headers=_csrf(operator_client)
    )
    assert c.status_code == 409, c.text
    assert c.json()["error"]["code"] == "TASK_ALREADY_TERMINAL", c.json()

    # "retry" is a re-submit under the same Idempotency-Key: a replay of the dead task, never a second run
    total_before = len(_executes(tap, task_id))
    r = operator_client.post(
        "/api/tasks",
        json={"instruction": NEW_INVOICE, "target_profile": PROFILE},
        headers={**_csrf(operator_client), "Idempotency-Key": key},
    )
    assert r.status_code == 200, r.text
    assert r.headers.get("Idempotent-Replay", "").lower() == "true", dict(r.headers)
    assert r.json()["id"] == task_id
    assert len(t["created_records"]) == 1, "customer was created twice"
    assert len(_executes(tap, task_id)) == total_before, "the replay executed browser actions"
    dup = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'task.duplicate_suppressed'",
        [task_id],
    )
    assert int(dup[0]["n"]) == 1
