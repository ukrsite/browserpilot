# ruff: noqa: E501
"""TC-S.44 / TC-6.20 / TC-6.21 / TC-14.12 / fencing rows of TC-12.* (plan S7b, architecture B6).

The fenced dispatch transaction (approvals.dispatch_fenced) is the single gate between "approved"
and "executed": the fencing UPDATE (owner match + RUNNING + live lease) is the FIRST statement, so
a lost lease, a cancelled task, a stolen ownership or a terminal status consumes NOTHING -- no
approval.consumed_at, no step 'dispatched', no action.dispatched audit, zero worker execute calls.
Each test drives the loop to a deterministic park (named provider barrier, or the SQL barrier on
the approved-but-unconsumed window) and then breaks exactly one fence condition before releasing.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Delta Plumbing"

PARAMS: dict[str, Any] = {
    "requested_scope": "customer",
    "customer": {"name": "Delta Plumbing"},
    "unsupported_intent": None,
}


def script(barrier_step: int | None = None, barrier: str | None = None) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Delta Plumbing"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Delta Plumbing."}},
    ]
    if barrier_step is not None and barrier is not None:
        steps[barrier_step]["barrier"] = barrier
    return {"name": "s7b-st44", "extract_params": PARAMS, "steps": steps, "faults": []}


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def submit(client: httpx.Client) -> str:
    r = client.post("/api/tasks", json={"instruction": NEW_CUSTOMER, "target_profile": PROFILE}, headers=_csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def trow(sqlx: Any, task_id: str) -> dict[str, Any]:
    return sqlx("owner")("SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [task_id])[0]


def wait_status(sqlx: Any, task_id: str, want: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if trow(sqlx, task_id)["status"] == want:
            return
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached {want}; last={trow(sqlx, task_id)}")


def wait_terminal(sqlx: Any, task_id: str, timeout: float = 150) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = trow(sqlx, task_id)
        if row["status"] in TERMINAL:
            return row
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={trow(sqlx, task_id)}")


def approve(client: httpx.Client, task_id: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            r = client.post(
                f"/api/approvals/{pend[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pend[0]["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            return
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for {task_id}")


def wait_decided_not_consumed(sqlx: Any, task_id: str, timeout: float = 60) -> str:
    """The SQL barrier: the window where approval_decide has committed but the fenced dispatch has
    not consumed -- poll-widened by BP_ORCH_POLL_SECONDS set by the caller."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = sqlx("owner")(
            "SELECT id FROM approvals WHERE task_id = %s AND status = 'approved' AND consumed_at IS NULL",
            [task_id],
        )
        if rows:
            return str(rows[0]["id"])
        time.sleep(0.1)
    raise AssertionError(f"never saw an approved-but-unconsumed approval for {task_id}")


def execute_count(tap: Any, task_id: str) -> int:
    return len([e for e in tap.records() if e["method"] == "POST" and f"/v1/contexts/{task_id}/execute" in e["path"]])


def dispatch_audits(sqlx: Any, task_id: str) -> int:
    return sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'"
        " AND payload->>'action_type' = 'click'",
        [task_id],
    )[0]["n"]


def baseline(tap: Any, sqlx: Any, task_id: str) -> tuple[int, int]:
    """Counts AT THE PARK POINT (plan S7b, QA "zero clicks / nothing executes" reading).

    A script parks at the provider call that proposes the gated click, so by then the run has
    legitimately dispatched every NON-gated step: the login click already wrote one
    action.dispatched with action_type='click', and five step executes plus the system's
    open_login_page navigate (agent_loop._initial_snapshot, the context starts on about:blank)
    already reached the worker. The QA promise is about the gated action AFTER the fence point,
    so the assertions compare against this baseline: a fenced-off dispatch adds NOTHING.
    """
    return execute_count(tap, task_id), dispatch_audits(sqlx, task_id)


# ------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-12.4")
@pytest.mark.tc("TC-S.44")
def test_expired_lease_blocks_dispatch_and_execution(sp, barriers, kill, sqlx, tap, operator_client, mock_api, clock):
    """Fence condition 1 (live lease): the loop parks at the click-proposal barrier; the lease is
    aged past expiry (the heartbeat cannot resurrect an expired lease); on release the fenced UPDATE
    matches zero rows -- nothing dispatches, nothing executes, and the janitor fails the run."""
    barriers.reset("TC-12.4")
    sp.custom(script(5, "TC-12.4"), name="tc124")
    sp.use("tc124", LEASE_TTL_SECONDS="8", JANITOR_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = submit(operator_client)
    barriers.wait("TC-12.4")
    e_before, n_before = baseline(tap, sqlx, tid)
    clock.shift_task(tid, 60.0, columns=("lease_expires_at",))
    barriers.go("TC-12.4")
    time.sleep(2.0)
    assert dispatch_audits(sqlx, tid) == n_before  # no action.dispatched for the click
    assert execute_count(tap, tid) == e_before  # nothing executed after the fence point
    assert mock_api.counts()["customers"] == before
    row = wait_terminal(sqlx, tid)  # janitor: fail_expired_runs
    assert row["failure_reason"] == "WORKER_INTERRUPTED" and row["needs_operator_review"]


@pytest.mark.tc("TC-14.12")
def test_stolen_ownership_refuses_double_dispatch(sp, barriers, sqlx, tap, operator_client, mock_api):
    """Fence condition 2 (owner match): with the run parked, the task's lease_owner is moved to a
    would-be second runner. The original dispatch fence matches zero rows: no step dispatched, no
    execute, the approval stays unconsumed -- a second dispatcher can never double-fire the action."""
    barriers.reset("TC-14.12")
    sp.custom(script(5, "TC-14.12"), name="tc1412")
    sp.use("tc1412", LEASE_TTL_SECONDS="6", JANITOR_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = submit(operator_client)
    barriers.wait("TC-14.12")
    e_before, n_before = baseline(tap, sqlx, tid)
    sqlx("owner")("UPDATE tasks SET lease_owner = 'intruder-instance' WHERE id = %s", [tid])
    barriers.go("TC-14.12")
    time.sleep(2.0)
    assert dispatch_audits(sqlx, tid) == n_before  # the click was never dispatched by anyone
    assert execute_count(tap, tid) == e_before
    assert mock_api.counts()["customers"] == before
    row = wait_terminal(sqlx, tid)
    assert row["failure_reason"] == "WORKER_INTERRUPTED"
    assert sqlx("owner")("SELECT 1 FROM approvals WHERE task_id = %s AND consumed_at IS NOT NULL", [tid]) == []


@pytest.mark.tc("TC-12.14")
def test_cancel_during_dispatch_window_executes_nothing(sp, barriers, sqlx, tap, operator_client, mock_api):
    """Fence condition 3 (status RUNNING): the task is cancelled while the loop is parked right
    before the click's dispatch. On release the fence matches zero rows; the run exits; the task
    stays CANCELLED with zero executions."""
    barriers.reset("TC-12.14")
    sp.custom(script(5, "TC-12.14"), name="tc1214")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = submit(operator_client)
    barriers.wait("TC-12.14")
    e_before, n_before = baseline(tap, sqlx, tid)
    r = operator_client.post(f"/api/tasks/{tid}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code == 200, r.text
    wait_status(sqlx, tid, "CANCELLED")
    barriers.go("TC-12.14")
    time.sleep(2.0)
    assert dispatch_audits(sqlx, tid) == n_before
    assert execute_count(tap, tid) == e_before
    assert mock_api.counts()["customers"] == before
    assert trow(sqlx, tid)["status"] == "CANCELLED"


@pytest.mark.tc("TC-12.10")
def test_sigstop_past_lease_fails_the_fence_on_resume(sp, barriers, stack, sqlx, tap, operator_client, mock_api, clock):
    """SIGSTOP the orchestrator at a barrier, let its lease age past expiry while frozen, SIGCONT:
    the woken dispatch fence must fail (nothing may execute on a lease someone else could have
    taken), the janitor (same tick, then its loop) fails the run, and clicks stay 0/1."""
    barriers.reset("TC-12.10")
    sp.custom(script(5, "TC-12.10"), name="tc1210")
    sp.use("tc1210", LEASE_TTL_SECONDS="5", JANITOR_SECONDS="4")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = submit(operator_client)
    barriers.wait("TC-12.10")
    e_before, n_before = baseline(tap, sqlx, tid)
    stack.run("kill", "-s", "SIGSTOP", "orchestrator")
    try:
        clock.shift_task(tid, 30.0, columns=("lease_expires_at",))
        time.sleep(1.0)
        stack.run("kill", "-s", "SIGCONT", "orchestrator")
        barriers.go("TC-12.10")
        row = wait_terminal(sqlx, tid)
        assert dispatch_audits(sqlx, tid) == n_before
        assert execute_count(tap, tid) == e_before
        assert mock_api.counts()["customers"] == before
        assert row["failure_reason"] == "WORKER_INTERRUPTED" and row["needs_operator_review"]
    finally:
        stack.run("kill", "-s", "SIGCONT", "orchestrator", check=False)  # never leave a frozen container


@pytest.mark.tc("TC-6.20")
def test_decided_not_consumed_window_cancel_and_lease_expiry(sp, barriers, kill, sqlx, clock, tap, operator_client, mock_api):
    """An approved-but-unconsumed approval (decision committed, the loop still in its poll window):
    (a) cancelling the task there ends it CANCELLED with consumed_at still NULL and zero executes;
    (b) expiring its lease there ends it FAILED/WORKER_INTERRUPTED, consumed_at NULL, zero executes.
    A sibling task's own consume in the same window proves consumption is per-approval-row."""
    sp.custom(script(), name="tc620")
    # TTL strictly above HEARTBEAT_SECONDS (10): with TTL == beat cadence a healthy run's own heartbeat would
    # hit the strict `lease_expires_at > now()` guard exactly at expiry and stop renewing -- phase-locked
    # self-failure of sibling run (c). (b) ages the lease explicitly, so the value carries no test intent.
    sp.use("tc620", POLL_SECONDS="5", JANITOR_SECONDS="3", LEASE_TTL_SECONDS="20")
    tap.clear()
    start = mock_api.counts()["customers"]

    # (a) cancel inside the decided-not-consumed window
    ta = submit(operator_client)
    approve(operator_client, ta)
    appr_a = wait_decided_not_consumed(sqlx, ta)
    e_a = execute_count(tap, ta)  # the pre-approval steps ran; the gated click must add nothing
    r = operator_client.post(f"/api/tasks/{ta}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code == 200, r.text
    wait_status(sqlx, ta, "CANCELLED")
    time.sleep(1.5)  # the old 1 s poll would dispatch here; POLL_SECONDS=5 gives the cancel the race
    assert sqlx("owner")("SELECT consumed_at IS NULL AS free FROM approvals WHERE id = %s", [appr_a])[0]["free"]
    assert execute_count(tap, ta) == e_a

    # (b) lease expiry inside the same window
    tb = submit(operator_client)
    approve(operator_client, tb)
    appr_b = wait_decided_not_consumed(sqlx, tb)
    e_b = execute_count(tap, tb)
    clock.shift_task(tb, 60.0, columns=("lease_expires_at",))
    row = wait_terminal(sqlx, tb)
    assert row["failure_reason"] == "WORKER_INTERRUPTED"
    assert sqlx("owner")("SELECT consumed_at IS NULL AS free FROM approvals WHERE id = %s", [appr_b])[0]["free"]
    assert execute_count(tap, tb) == e_b

    # a sibling run completes normally in the same window, consuming exactly its own approval
    tc = submit(operator_client)
    approve(operator_client, tc)
    wait_terminal(sqlx, tc, timeout=240)
    consumed = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE consumed_at IS NOT NULL")
    assert consumed[0]["n"] == 1
    assert mock_api.counts()["customers"] == start + 1


@pytest.mark.tc("TC-6.21")
def test_execute_timeout_and_drop_are_never_retried_after_dispatch(sp, barriers, sqlx, tap, operator_client, mock_api):
    """After dispatch (approval consumed) the sensitive execute is held past the RPC timeout, then
    in a second run dropped outright: exactly one execute attempt each, step outcome_unknown, task
    WORKER_INTERRUPTED with review; at most one record across both runs; the steps view still shows
    the approved payload for the unknown step."""
    barriers.reset("TC-6.21t")
    sp.custom(script(5, "TC-6.21t"), name="tc621")
    sp.use("tc621", WORKER_TIMEOUT_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]

    # timeout variant: the request is forwarded late (the click may land), but never a second time
    t1 = submit(operator_client)
    barriers.wait("TC-6.21t")
    e1 = execute_count(tap, t1)  # the gated click may add exactly one attempt at +1 over the parked baseline
    tap.inject(f"/v1/contexts/{t1}/execute", "delay", delay_ms=9000)
    barriers.go("TC-6.21t")
    approve(operator_client, t1)
    row = wait_terminal(sqlx, t1)
    assert row["failure_reason"] == "WORKER_INTERRUPTED" and row["needs_operator_review"]
    st = sqlx("owner")("SELECT state FROM task_steps WHERE task_id = %s AND action_type = 'click'", [t1])
    assert st[-1]["state"] == "outcome_unknown"
    assert execute_count(tap, t1) <= e1 + 1
    time.sleep(9.5)  # the delayed forward lands; counts stay bounded
    assert execute_count(tap, t1) == e1 + 1
    assert mock_api.counts()["customers"] - before <= 1
    # the step's report line still carries its approved payload: the approval row is decided and its
    # hash is recorded on the step (what the UI renders), untouched by the unknown outcome
    appr = sqlx("owner")(
        "SELECT a.status FROM approvals a JOIN task_steps s ON a.step_id = s.id"
        " WHERE s.task_id = %s AND s.action_type = 'click'",
        [t1],
    )
    assert appr and appr[0]["status"] == "approved"

    # drop variant: the connection is closed without forwarding -- also exactly one attempt
    barriers.reset("TC-6.21d")
    sp.custom(script(5, "TC-6.21d"), name="tc621d")
    sp.use("tc621d", WORKER_TIMEOUT_SECONDS="30")
    tap.clear_rules()
    t2 = submit(operator_client)
    barriers.wait("TC-6.21d")
    e2 = execute_count(tap, t2)
    tap.inject(f"/v1/contexts/{t2}/execute", "drop", hold_s=8)
    barriers.go("TC-6.21d")
    approve(operator_client, t2)
    row2 = wait_terminal(sqlx, t2)
    assert row2["failure_reason"] == "WORKER_INTERRUPTED"
    assert execute_count(tap, t2) <= e2 + 1
    assert mock_api.counts()["customers"] - before <= 1
    tap.clear()
