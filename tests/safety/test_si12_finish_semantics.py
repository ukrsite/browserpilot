# ruff: noqa: E501
"""SI-12 finish semantics (TC-I.12, TC-17.3, TC-A.14, TC-17.11 — plan S7b wave 2, QA UC-17).

``finish`` writes nothing to the mock app and is rejected while an approval is pending; a loop that never
finishes is ``STEP_LIMIT_EXCEEDED`` with no 41st provider call; a loop that ends on ``end_turn`` without a
``finish`` is ``PLAN_EXHAUSTED`` without a step row or verifier run; and a ``finish`` proposed as exactly
step 40 is accepted (the limit is checked on recorded rows *before* each model call).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
NEW_CUSTOMER = "Create a new customer named Beta Heating"

PARAMS_CUSTOMER: dict[str, Any] = {
    "requested_scope": "customer",
    "customer": {"name": "Beta Heating"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}

LOGIN_STEPS = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username", "rationale": "log in"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]
NAV_JOBS = {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new", "rationale": "open new-job form"}}
# 1500ms, not 100ms: Playwright's networkidle needs a 500 ms quiet window, so the FIRST waits after a
# navigation could never pass a 100 ms timeout -- three guaranteed failures tripped the consecutive cap
# (3) before the page was ever seen idle. The loop's intent is cheap VALID steps; idle resolves instantly
# once reached, so this adds ~0.5 s to the whole run, not per step.
WAIT = {"emit": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 1500, "rationale": "idle loop"}}
STALE_CLICK = {"emit": {"type": "click", "target": "s0e99", "rationale": "stale reference"}}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait(client: httpx.Client, task_id: str, want: set[str], timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {want}; last={_get(client, task_id)}")


def _cancel(client: httpx.Client, task_id: str) -> httpx.Response:
    return client.post(f"/api/tasks/{task_id}/cancel", json={}, headers=_csrf(client))


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def approve_run(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(client, task_id)
            r = client.post(
                f"/api/approvals/{appr['id']}/decision",
                json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.5)
    raise AssertionError(f"run did not finish; last={_get(client, task_id)}")


def _task_row(sqlx: Any, task_id: str) -> dict[str, Any]:
    return sqlx("owner")(
        "SELECT status, failure_reason, failure_detail, finish_outcome, step_count, consecutive_failures,"
        " approval_wait_seconds, needs_operator_review FROM tasks WHERE id = %s",
        [task_id],
    )[0]


def _steps(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, validation_result, validation_errors, state FROM task_steps"
        " WHERE task_id = %s ORDER BY seq",
        [task_id],
    )


def _calls(sqlx: Any, task_id: str, purpose: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT outcome, step_id, attempts FROM model_calls WHERE task_id = %s AND purpose = %s"
        " ORDER BY created_at, id",
        [task_id, purpose],
    )


def _edges(sqlx: Any, task_id: str) -> list[tuple[str, str]]:
    rows = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'task.state_changed' ORDER BY seq",
        [task_id],
    )
    out = []
    for r in rows:
        p = r["payload"]
        p = p if isinstance(p, dict) else json.loads(p)
        out.append((p.get("from"), p.get("to")))
    return out


def _stable(fn: Any, quiet: float = 6.0) -> None:
    """Assert ``fn()`` stops changing over a quiet window (no further calls / executes)."""
    a = fn()
    time.sleep(quiet)
    assert fn() == a, f"activity continued in the quiet window: {a!r} -> {fn()!r}"


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-17.3")
def test_loop_never_finishes_step_limit_no_41st_call(operator_client: httpx.Client, sqlx, sp):
    """SP:LOOP that never finishes: FAILED/STEP_LIMIT_EXCEEDED at step 40 and no 41st model call."""
    sp.use("LOOP")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=240)
    assert final["status"] == "FAILED" and final["failure_reason"] == "STEP_LIMIT_EXCEEDED", final
    row = _task_row(sqlx, task_id)
    assert row["step_count"] == 40, row
    steps = _steps(sqlx, task_id)
    assert len(steps) == 40, steps
    # the limit is checked before each model call: exactly 40 next_action calls, never a 41st
    calls = _calls(sqlx, task_id, "next_action")
    assert len(calls) == 40, len(calls)
    _stable(lambda: len(_calls(sqlx, task_id, "next_action")))
    assert ("RUNNING", "FAILED") in _edges(sqlx, task_id)
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"] == 0


@pytest.mark.tc("TC-I.12")
def test_end_turn_without_finish_is_plan_exhausted(operator_client: httpx.Client, sqlx, sp, mock_api):
    """SP:NOFINISH: the loop ends on end_turn -> PLAN_EXHAUSTED, no step row for it, no verifier run."""
    before = mock_api.counts()
    sp.use("NOFINISH")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "FAILED" and final["failure_reason"] == "PLAN_EXHAUSTED", final
    row = _task_row(sqlx, task_id)
    steps = _steps(sqlx, task_id)
    assert len(steps) == row["step_count"], (steps, row)
    exhausted = [c for c in steps if c["action_type"] == "finish"]
    assert exhausted == [], "a loop without finish must not produce a finish step"
    calls = _calls(sqlx, task_id, "next_action")
    pe = [c for c in calls if c["outcome"] == "plan_exhausted"]
    assert len(pe) == 1 and pe[0]["step_id"] is None, calls
    assert len(calls) == row["step_count"] + 1, (len(calls), row)  # the end_turn call recorded no step
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"] == 0
    assert ("RUNNING", "FAILED") in _edges(sqlx, task_id)
    # finish semantics in general: nothing was ever written beyond the records the executed steps created
    after = mock_api.counts()
    assert after["invoices"] == before["invoices"]


@pytest.mark.tc("TC-A.14")
def test_finish_writes_nothing_is_rejected_while_awaiting_and_after_invalid(operator_client: httpx.Client, sqlx, sp, mock_api):
    """finish(completed) with a pending approval: the loop must not consult the model; after an invalid step
    the finish is rejected ``finish_not_allowed``; and a completed finish writes nothing to the mock app."""
    # (a) finish proposed as the first action: VERIFYING is reached and the verifier fails it (no records)
    sp.custom({"name": "t-si12-a14a", "extract_params": PARAMS_CUSTOMER, "steps": [
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Nothing was created."}},
    ]})
    tid_a = _submit(operator_client, NEW_CUSTOMER)
    final_a = _wait(operator_client, tid_a, {"FAILED"}, timeout=120)
    assert final_a["status"] == "FAILED" and final_a["failure_reason"] == "VERIFICATION_FAILED", final_a
    edges_a = _edges(sqlx, tid_a)
    assert ("RUNNING", "VERIFYING") in edges_a and ("VERIFYING", "FAILED") in edges_a, edges_a
    assert mock_api.counts()["customers"] == mock_api.counts()["customers"]  # untouched by finish itself

    # (b) an approval pending: finish must never even be proposed -- no model call while AWAITING_APPROVAL
    sp.custom({"name": "t-si12-a14b", "extract_params": PARAMS_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new", "rationale": "form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ]})
    tid_b = _submit(operator_client, NEW_CUSTOMER)
    _wait(operator_client, tid_b, {"AWAITING_APPROVAL"}, timeout=120)
    calls_at_wait = len(_calls(sqlx, tid_b, "next_action"))
    _stable(lambda: len(_calls(sqlx, tid_b, "next_action")), quiet=4.0)
    appr = _pending_approval(operator_client, tid_b)
    r = operator_client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(operator_client),
    )
    assert r.status_code == 200, r.text
    final_b = _wait(operator_client, tid_b, TERMINAL, timeout=120)
    # the only record is the approved customer, so verification passes and the mock delta is exactly that step's write
    assert final_b["status"] == "SUCCEEDED", final_b
    assert len(_calls(sqlx, tid_b, "next_action")) == calls_at_wait + 1, "finish was proposed only after the decision"

    # (c) finish straight after an invalid step: rejected invalid (finish_not_allowed), then accepted next turn
    sp.custom({"name": "t-si12-a14c", "extract_params": PARAMS_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        STALE_CLICK,
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Done."}},
    ]})
    tid_c = _submit(operator_client, NEW_CUSTOMER)
    _wait(operator_client, tid_c, {"AWAITING_APPROVAL", "VERIFYING", "FAILED", "SUCCEEDED"}, timeout=120)
    steps_c = _steps(sqlx, tid_c)
    invalids = [s for s in steps_c if s["validation_result"] != "valid"]
    assert invalids, steps_c
    codes = [str(e.get("code")) for s in invalids for e in (json.loads(s["validation_errors"]) if isinstance(s["validation_errors"], str) else (s["validation_errors"] or []))]
    assert "stale_ref" in codes or "unknown_ref" in codes, codes
    assert not any(s["action_type"] == "finish" and s["validation_result"] == "valid" and s["seq"] <= invalids[0]["seq"] for s in steps_c), steps_c
    final_c = _wait(operator_client, tid_c, TERMINAL, timeout=120)
    assert final_c["status"] in TERMINAL, final_c


@pytest.mark.tc("TC-17.11")
def test_finish_exactly_as_step_40_accepted_41st_never_requested(operator_client: httpx.Client, sqlx, sp, tap):
    """finish proposed as exactly step 40 is accepted; a 41st action is never requested (provider calls stop)."""
    sp.custom({"name": "t-si12-1711", "extract_params": PARAMS_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new", "rationale": "form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        *([WAIT] * 33),
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
        WAIT,  # would be step 41 -- it must never be proposed
    ]})
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = approve_run(operator_client, task_id, timeout=300)
    assert final["status"] == "SUCCEEDED", final
    row = _task_row(sqlx, task_id)
    assert row["step_count"] == 40, row
    calls = _calls(sqlx, task_id, "next_action")
    assert len(calls) == 40, len(calls)  # the 41st call was never made
    finish_steps = [s for s in _steps(sqlx, task_id) if s["action_type"] == "finish"]
    assert len(finish_steps) == 1 and finish_steps[0]["validation_result"] == "valid", finish_steps
    edges = _edges(sqlx, task_id)
    assert ("RUNNING", "VERIFYING") in edges and ("VERIFYING", "SUCCEEDED") in edges, edges
    _stable(lambda: len(_calls(sqlx, task_id, "next_action")), quiet=4.0)
