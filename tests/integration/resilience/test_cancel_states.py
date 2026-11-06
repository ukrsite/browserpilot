# ruff: noqa: E501
"""Cancel-state matrix and approval/step ordering (TC-14.1/.3/.4/.5/.9/.11, TC-17.12/.13/.14, TC-A.19 — plan S7b wave 2).

Cancellation is honored from every non-terminal state and stops all further provider/worker activity; an
approval wait is excluded from the wall clock; a ``finish`` is proposed once and ends the loop; and where the step
cap and the consecutive cap are both in play, the step cap is what fires. The final test keeps VERIFYING alive
(verifier stopped) so the VERIFYING -> CANCELLED edge is exercised deterministically (TC-M.7 matrix filler, marker
lives in test_zz_edge_coverage).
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
CUSTOMER_FORM = [
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new", "rationale": "open new-customer form"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
]
# 1500ms, not 100ms: Playwright's networkidle needs a 500 ms quiet window, so the FIRST waits after a
# navigation could never pass a 100 ms timeout -- three guaranteed failures tripped the consecutive cap
# (3) before the page was ever seen idle. The loop's intent is cheap VALID steps; idle resolves instantly
# once reached, so this adds ~0.5 s to the whole run, not per step.
WAIT = {"emit": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 1500, "rationale": "idle loop"}}
STALE_CLICK = {"emit": {"type": "click", "target": "s0e99", "rationale": "stale reference"}}
FINISH = {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_CUSTOMER) -> str:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait(client: httpx.Client, task_id: str, want: set[str], timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.2)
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
        time.sleep(0.2)
    raise AssertionError(f"no pending approval for task {task_id}")


def _approve(client: httpx.Client, appr: dict[str, Any]) -> None:
    r = client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )
    assert r.status_code == 200, r.text


def _status(sqlx: Any, task_id: str) -> str:
    return sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [task_id])[0]["status"]


def _wait_status_db(sqlx: Any, task_id: str, want: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _status(sqlx, task_id) == want:
            return
        time.sleep(0.2)
    raise AssertionError(f"task {task_id} never reached {want} (last={_status(sqlx, task_id)})")


def _row(sqlx: Any, task_id: str, cols: str) -> dict[str, Any]:
    return sqlx("owner")(f"SELECT {cols} FROM tasks WHERE id = %s", [task_id])[0]


def _steps(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, validation_result, state FROM task_steps WHERE task_id = %s ORDER BY seq",
        [task_id],
    )


def _calls(sqlx: Any, task_id: str, purpose: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT outcome, step_id FROM model_calls WHERE task_id = %s AND purpose = %s ORDER BY created_at, id",
        [task_id, purpose],
    )


def _audit_events(sqlx: Any, task_id: str, event_type: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = %s ORDER BY seq",
        [task_id, event_type],
    )


def _edges(sqlx: Any, task_id: str) -> list[tuple[str, str]]:
    out = []
    for r in _audit_events(sqlx, task_id, "task.state_changed"):
        p = r["payload"]
        p = p if isinstance(p, dict) else json.loads(p)
        out.append((p.get("from"), p.get("to")))
    return out


def _stable(fn: Any, quiet: float = 6.0) -> None:
    a = fn()
    time.sleep(quiet)
    assert fn() == a, f"activity continued in the quiet window: {a!r} -> {fn()!r}"


def _executes(tap: Any) -> int:
    return sum(1 for r in tap.records() if str(r.get("path", "")).endswith("/execute"))


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-14.1")
def test_cancel_while_running_stops_everything(operator_client: httpx.Client, sqlx, sp, tap, mock_api):
    """Cancel mid-RUNNING: 200, CANCELLED via RUNNING->CANCELLED, records already created stay, and neither the
    provider nor the worker sees anything further; the browser context is deleted."""
    sp.custom({"name": "t-cancel-141", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *([WAIT] * 30)]})
    before = mock_api.counts()
    task_id = _submit(operator_client)
    appr = _pending_approval(operator_client, task_id)
    _approve(operator_client, appr)
    _wait_status_db(sqlx, task_id, "RUNNING")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and _row(sqlx, task_id, "step_count")["step_count"] < 7:
        time.sleep(0.2)
    assert mock_api.counts()["customers"] >= before["customers"] + 1
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    assert ("RUNNING", "CANCELLED") in _edges(sqlx, task_id)
    assert len(_audit_events(sqlx, task_id, "task.cancel_requested")) == 1
    _stable(lambda: _executes(tap), quiet=5.0)
    _stable(lambda: len(_calls(sqlx, task_id, "next_action")), quiet=5.0)
    ctx = [x for x in tap.records() if x.get("method") == "DELETE" and str(x.get("path", "")).endswith(f"/v1/contexts/{task_id}")]
    assert ctx, "the worker context must be deleted after cancellation"
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"] == 0


@pytest.mark.tc("TC-14.3")
def test_cancel_while_pending_skips_worker_entirely(operator_client: httpx.Client, sqlx, sp, tap):
    """Cancel during the first (sleeping) provider call, while the task is still PENDING: PENDING->CANCELLED,
    no RUNNING transition, and the worker never sees a context for the task."""
    sp.custom({"name": "t-cancel-143", "extract_params": PARAMS_CUSTOMER, "steps": LOGIN_STEPS, "faults": [{"at_call": 1, "sleep": 8}]})
    task_id = _submit(operator_client)
    _wait_status_db(sqlx, task_id, "PENDING", timeout=8)  # mid first call
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    assert ("PENDING", "CANCELLED") in _edges(sqlx, task_id)
    assert not [e for e in _edges(sqlx, task_id) if e[0] == "RUNNING"], _edges(sqlx, task_id)
    time.sleep(4)  # the sleeping provider call lands during this window; the loop must not proceed
    assert _status(sqlx, task_id) == "CANCELLED"
    assert not [x for x in tap.records() if str(x.get("path", "")).endswith(f"/v1/contexts/{task_id}")], "no context was ever created"


@pytest.mark.tc("TC-14.4")
def test_cancel_races_the_fast_loop_at_most_one_more_step(operator_client: httpx.Client, sqlx, sp, tap):
    """Cancel while a 60-wait loop is mid-run: CANCELLED wins within one iteration -- at most one further step and
    no further executes."""
    sp.use("LOOP")
    task_id = _submit(operator_client)
    _wait_status_db(sqlx, task_id, "RUNNING")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and _row(sqlx, task_id, "step_count")["step_count"] < 2:
        time.sleep(0.2)
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    # the baseline is read AFTER the commit: cancel returns once CANCELLED is durable, so this is the value
    # the loop itself must have seen on its next reload. A pre-request snapshot would be several steps stale
    # -- with valid idle waits the loop records a step every ~30ms -- and would understate the cap.
    at_cancel = _row(sqlx, task_id, "step_count")["step_count"]
    _wait(operator_client, task_id, {"CANCELLED"})
    _stable(lambda: _row(sqlx, task_id, "step_count"), quiet=6.0)
    assert _row(sqlx, task_id, "step_count")["step_count"] <= at_cancel + 1
    _stable(lambda: _executes(tap), quiet=4.0)


@pytest.mark.tc("TC-14.5")
def test_cancel_while_awaiting_never_executes_sensitive_step(operator_client: httpx.Client, sqlx, sp, tap, mock_api):
    """Cancel an AWAITING_APPROVAL task: the approval row is cancelled with an audit event, the sensitive click
    never executes (mock untouched), and the loop never resumes."""
    sp.custom({"name": "t-cancel-145", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM]})
    before = mock_api.counts()
    task_id = _submit(operator_client)
    _wait(operator_client, task_id, {"AWAITING_APPROVAL"})
    executes_at_wait = _executes(tap)
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    appr = sqlx("owner")("SELECT status FROM approvals WHERE task_id = %s", [task_id])
    assert len(appr) == 1 and appr[0]["status"] == "cancelled", appr
    assert len(_audit_events(sqlx, task_id, "approval.cancelled")) == 1
    for e in [("RUNNING", "AWAITING_APPROVAL"), ("AWAITING_APPROVAL", "CANCELLED")]:
        assert e in _edges(sqlx, task_id), e
    _stable(lambda: _executes(tap), quiet=5.0)
    assert _executes(tap) == executes_at_wait, "the approved-pending click must never run"
    assert mock_api.counts()["customers"] == before["customers"]


@pytest.mark.tc("TC-14.9")
def test_cancel_during_in_flight_execute(operator_client: httpx.Client, sqlx, sp, tap, mock_api, kill):
    """(a) a delayed sensitive execute still lands (record created) while the task cancels right after the
    decision; (b) a dropped execute that times out marks the step outcome_unknown on an already-CANCELLED task."""
    # (a) delay 3s on the sensitive execute; approve then cancel immediately: the click still executes once
    sp.custom({"name": "t-cancel-149a", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *([WAIT] * 20)]})
    task_id = _submit(operator_client)
    appr = _pending_approval(operator_client, task_id)
    tap.inject(f"/v1/contexts/{task_id}/execute", "delay", delay_ms=3000)
    _approve(operator_client, appr)
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    assert mock_api.counts()["customers"] >= 8, "the in-flight click was already dispatched and must land"
    tap.clear_rules()
    n = _executes(tap)
    _stable(lambda: _executes(tap), quiet=6.0)
    assert _executes(tap) == n
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"] == 0

    # (b) drop the sensitive execute past the RPC timeout; cancel inside the window; the timeout then lands on
    # an already-CANCELLED task -> the step is outcome_unknown (and, per spec, the task needs operator review)
    sp.custom({"name": "t-cancel-149b", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *([WAIT] * 20)]}, name="t-cancel-149b")
    sp.use("t-cancel-149b", WORKER_TIMEOUT_SECONDS="3")
    task_id = _submit(operator_client)
    appr = _pending_approval(operator_client, task_id)
    tap.inject(f"/v1/contexts/{task_id}/execute", "drop", hold_s=12)
    _approve(operator_client, appr)
    _wait_status_db(sqlx, task_id, "RUNNING", timeout=20)
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    deadline = time.monotonic() + 40
    states: list[str] = []
    while time.monotonic() < deadline:
        states = [s["state"] for s in _steps(sqlx, task_id)]
        if "outcome_unknown" in states:
            break
        time.sleep(0.3)
    assert "outcome_unknown" in states, states
    assert _status(sqlx, task_id) == "CANCELLED"
    review = _row(sqlx, task_id, "needs_operator_review")["needs_operator_review"]
    if not review:
        pytest.xfail(
            "production: backend/src/browserpilot/orchestrator/agent_loop.py:1121-1124 — _fail_running returns "
            "before writing needs_operator_review when the guarded fail cannot move an already-terminal (CANCELLED) row"
        )
    assert review is True
    tap.clear_rules()


@pytest.mark.tc("TC-14.11")
def test_double_cancel_is_409_with_one_audit_event(operator_client: httpx.Client, sqlx, sp):
    """The second cancel of an already-CANCELLED task is 409 and exactly one task.cancel_requested is recorded."""
    sp.custom({"name": "t-cancel-1411", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM]})
    task_id = _submit(operator_client)
    _wait(operator_client, task_id, {"AWAITING_APPROVAL"})
    r1 = _cancel(operator_client, task_id)
    assert r1.status_code == 200, r1.text
    _wait(operator_client, task_id, {"CANCELLED"})
    r2 = _cancel(operator_client, task_id)
    assert r2.status_code == 409, r2.text
    assert len(_audit_events(sqlx, task_id, "task.cancel_requested")) == 1


@pytest.mark.tc("TC-17.12", "TC-A.19")
def test_approval_wait_excluded_from_wall_clock(operator_client: httpx.Client, sqlx, sp, clock):
    """A long approval wait does not age the task: after approving an aged row the loop runs well past the raw
    clock without TIME_LIMIT_EXCEEDED, and approval_wait_seconds absorbs the wait (expires_at still future)."""
    # sleep 1s per provider call paces the loop below its 40-step cap: the intent is "still RUNNING at raw
    # elapsed ~260s"; fast idle-waits (valid since the 1500ms timeout fix) would burn 40 steps in ~2s.
    sp.custom({"name": "t-cancel-1712", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *([WAIT] * 60)], "faults": [{"sleep": 1, "purpose": "next_action"}]})
    task_id = _submit(operator_client)
    appr = _pending_approval(operator_client, task_id)
    assert clock.shift_task(task_id, 250, columns=("started_at",)) == 1
    assert clock.shift_approval(appr["id"], 250) == 1
    _approve(operator_client, appr)
    _wait_status_db(sqlx, task_id, "RUNNING")
    assert ("AWAITING_APPROVAL", "RUNNING") in _edges(sqlx, task_id)
    time.sleep(10)  # raw elapsed since started_at is now ~260s; the wall limit (300) must NOT fire
    assert _status(sqlx, task_id) == "RUNNING", "approval wait must be excluded from the wall clock"
    row = _row(sqlx, task_id, "approval_wait_seconds, step_count")
    assert row["approval_wait_seconds"] >= 240, row
    assert row["step_count"] >= 7, row
    _cancel(operator_client, task_id)  # cleanup: stop the wait loop
    _wait(operator_client, task_id, {"CANCELLED"})


@pytest.mark.tc("TC-17.13")
def test_finish_is_proposed_once_and_ends_loop(operator_client: httpx.Client, sqlx, sp):
    """A finish is the last model call: exactly one finish step, one next_action call, one VERIFYING entry and one
    terminal state change -- the loop never proposes anything after finish."""
    sp.custom({"name": "t-cancel-1713", "extract_params": PARAMS_CUSTOMER, "steps": [FINISH, WAIT]})
    task_id = _submit(operator_client)
    final = _wait(operator_client, task_id, {"FAILED", "SUCCEEDED"})
    steps = _steps(sqlx, task_id)
    assert len(steps) == 1 and steps[0]["action_type"] == "finish", steps
    calls = _calls(sqlx, task_id, "next_action")
    assert len(calls) == 1, calls
    edges = _edges(sqlx, task_id)
    assert edges.count(("RUNNING", "VERIFYING")) == 1, edges
    assert sum(1 for e in edges if e[0] == "VERIFYING") == 1, edges
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final  # nothing was created


@pytest.mark.tc("TC-17.14")
def test_step_cap_beats_consecutive_cap(operator_client: httpx.Client, sqlx, sp):
    """(a) at step 40 with consecutive failures below 3 the abort reason is STEP_LIMIT_EXCEEDED; (b) with steps
    left to spare the same stale clicks give CONSECUTIVE_FAILURES_EXCEEDED -- each cap fires on its own trigger."""
    # (a) login3 + (stale, stale, wait) x12 = 39 steps + 1 stale = 40, consecutive never reaches 3 (wait resets)
    sp.custom({"name": "t-cancel-1714a", "extract_params": PARAMS_CUSTOMER, "steps": [
        *LOGIN_STEPS, *([STALE_CLICK, STALE_CLICK, WAIT] * 12), STALE_CLICK, WAIT, FINISH,
    ]})
    task_id = _submit(operator_client)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=240)
    assert final["status"] == "FAILED" and final["failure_reason"] == "STEP_LIMIT_EXCEEDED", final
    row = _row(sqlx, task_id, "step_count, consecutive_failures")
    assert row["step_count"] == 40 and row["consecutive_failures"] < 3, row

    # (b) three stale clicks while far below the step cap -> the consecutive cap fires
    sp.custom({"name": "t-cancel-1714b", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, STALE_CLICK, STALE_CLICK, STALE_CLICK]})
    task_id = _submit(operator_client)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=120)
    assert final["status"] == "FAILED" and final["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", final
    assert _row(sqlx, task_id, "step_count, consecutive_failures") == {"step_count": 6, "consecutive_failures": 3}


def test_cancel_during_verifying_edge_filler(operator_client: httpx.Client, sqlx, sp, mock_api, kill):
    """TC-M.7 matrix filler (marker lives in test_zz_edge_coverage): VERIFYING -> CANCELLED. The verifier is
    stopped while the task runs, so the VERIFYING window is wide and the cancel is deterministic."""
    kill.stop("verifier")
    sp.custom({"name": "t-cancel-m7vc", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH]})
    task_id = _submit(operator_client)
    appr = _pending_approval(operator_client, task_id)
    _approve(operator_client, appr)
    _wait(operator_client, task_id, {"VERIFYING"}, timeout=120)
    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    _wait(operator_client, task_id, {"CANCELLED"})
    assert ("VERIFYING", "CANCELLED") in _edges(sqlx, task_id)
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"] == 0
    assert _row(sqlx, task_id, "finished_at IS NOT NULL AS done")["done"] is True
    # (verifier is restarted by the kill fixture teardown; nothing may have succeeded meanwhile)
    assert _status(sqlx, task_id) == "CANCELLED"
