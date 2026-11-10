# ruff: noqa: E501
"""TC-A.11 (plan S9): the KILL matrix on the real stack — every restart outcome, and nothing ever doubles.

The umbrella of TC-12.1..12.20 / TC-6.21 (members pre-asserted in S5, S7b and S8): an expired run lease never
resumes a task — recovery terminalizes it ``FAILED/WORKER_INTERRUPTED`` with ``needs_operator_review``, closing
dispatched steps by class (sensitive ``outcome_unknown`` because its effect may exist in the target app,
non-sensitive ``failed``), cancelling pending approvals, and leaving ``PENDING`` and ``VERIFYING`` tasks and api
restarts untouched. Seven legs: orchestrator killed while an execute is parked mid-run, the browser worker
killed under a parked execute (its three retries then hit a down worker — INFRASTRUCTURE_UNAVAILABLE with the
step closed ``failed``; the restart flavour, where a back-up worker answers ``unknown context``, is pinned by
TC-12.7 in ``test_st46_restart_fail_safe``), a parked SENSITIVE execute whose orchestrator dies before it
resolves, a kill while AWAITING_APPROVAL, a kill+start while the task is PENDING, an orchestrator restart while
the task sits in VERIFYING, and an api restart that must affect nothing (DB-backed session survives). Every leg
ends with ``_assert_no_dupes`` — at most one edge entering a terminal state and no self-loop, no step in a
live state after terminalization, no double-closed approval.

Where a leg needs a step visibly ``dispatched`` it parks the execute in flight through the tap (a ``drop`` rule,
held long enough to outlast the kill) instead of racing the ~1 s window between the commit and the RPC: a
SIGKILL at a parked step is a clean process death, while a ``restart``'s graceful drain would let the dying
loop's own cleanup interleave with the kill and reorder the very edges under count. The run's first ``/execute``
is the step-less system login navigation (``agent_loop._initial_snapshot``), so rules armed at submit carry a
one-shot fast-forward for it; rules armed after a gate do not.

The lease is shifted into the past with owner SQL immediately after each kill so recovery converges on one
janitor tick (≤ ~31 s with the test-stack defaults lease=30 / janitor=30) — the "shift the DB clock" allowance
of the testing rules; nothing sleeps on wall-clock for correctness.
"""

from __future__ import annotations

import contextlib
import time
from typing import Any

import httpx
import pytest

from tests.integration.core.test_provider_wire_runs import (
    NEW_INVOICE,
    TERMINAL,
    _csrf,
    _get,
    _pending_approval,
    _wait,
    approve_run,
)
from tests.integration.scan import runner

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-A.11")]

_LIVE_STEP_STATES = ("proposed", "awaiting_approval", "approved", "dispatched")


def _assert_no_dupes(x: Any, tid: str) -> None:
    """No terminalization ever doubles: ≤1 edge entering a terminal state, no self-loop edge, no step left
    live, no approval double-cancelled. The approval cycle (RUNNING ↔ AWAITING_APPROVAL) legitimately repeats
    once per gate of the script — the NEW script has three gates — so per-(from, to) counts are NOT the
    invariant here; doubled terminalization shows up as a second edge into a terminal state or a self-loop."""
    edges = x(
        "SELECT payload->>'from' AS f, payload->>'to' AS t FROM audit_events"
        " WHERE task_id = %s AND event_type = 'task.state_changed'",
        [tid],
    )
    assert all(e["f"] != e["t"] for e in edges), edges
    terminal = x(
        "SELECT payload->>'to' AS t, count(*) AS c FROM audit_events"
        " WHERE task_id = %s AND event_type = 'task.state_changed'"
        " AND payload->>'to' IN ('SUCCEEDED', 'FAILED', 'CANCELLED') GROUP BY 1",
        [tid],
    )
    assert all(e["c"] <= 1 for e in terminal), terminal
    live = x(
        "SELECT id FROM task_steps WHERE task_id = %s AND state = ANY(%s)",
        [tid, list(_LIVE_STEP_STATES)],
    )
    assert live == [], f"steps left live after terminalization: {live}"
    dbl = x(
        "SELECT task_id FROM approvals WHERE task_id = %s AND status = 'cancelled' GROUP BY task_id HAVING count(*) > 1",
        [tid],
    )
    assert dbl == [], dbl


def _shift_lease(x: Any, tid: str) -> None:
    x("UPDATE tasks SET lease_expires_at = now() - interval '1 second' WHERE id = %s", [tid])


def _dispatch_barrier(x: Any, tid: str, kill: Any, service: str, *, sensitive: bool = False) -> None:
    """SIGKILL ``service`` the moment a step of this run is parked in ``dispatched`` (guaranteed by the armed
    tap rules; see the module docstring)."""
    sql = (
        "SELECT 1 FROM task_steps WHERE task_id = %s AND state = 'dispatched'"
        + (" AND policy_class = 'sensitive'" if sensitive else "")
        + " LIMIT 1"
    )
    kill.when(lambda s, p=None: x(s, [tid]), sql, service, action="kill", timeout=120)


def _approve(client: httpx.Client, tid: str) -> None:
    appr = _pending_approval(client, tid)
    r = client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )
    assert r.status_code == 200, r.text


def _hold_executes(tap: Any, tid: str, hold_s: int = 45, *, skip_nav: bool = False) -> None:
    """Park every ``/execute`` for this task (drop: hold the connection open, then close it without an answer).
    ``skip_nav`` is for rules armed before the run's system login navigation: a one-shot 10 ms fast-forward
    forwards that step-less first call, so the drop lands on the first MODEL step (the one with a task_steps row
    the kill barrier polls for)."""
    ex = f"/v1/contexts/{tid}/execute"
    rules: list[dict[str, Any]] = []
    if skip_nav:
        rules.append({"route": ex, "action": "delay", "delay_ms": 10, "times": 1})
    rules.append({"route": ex, "action": "drop", "hold_s": hold_s})
    tap.set_rules(rules)


def _drive_until(client: httpx.Client, tid: str, want: set[str], timeout: float = 240) -> dict[str, Any]:
    """approve_run's shape, stopping at a non-terminal ``want`` status (the NEW script gates three times; a
    leg that must park the run in VERIFYING has to clear all three gates on the way)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, tid)
        if t["status"] in want or t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            _approve(client, tid)
            continue
        time.sleep(0.5)
    raise AssertionError(f"run never reached {sorted(want)}; last={_get(client, tid)}")


# --------------------------------------------------------------------------------------------- legs


def test_orchestrator_restart_mid_run(operator_client: httpx.Client, sqlx: Any, sp, kill, tap) -> None:
    """A dead run: FAILED/WORKER_INTERRUPTED, flagged, dispatched steps class-closed, nothing doubled."""
    x = sqlx("owner")
    sp.use("NEW")
    tap.clear_rules()
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        _hold_executes(tap, tid, skip_nav=True)  # step 1 parks dispatched; the kill barrier is deterministic
        _dispatch_barrier(x, tid, kill, "orchestrator")
        _shift_lease(x, tid)
        kill.start("orchestrator")
        kill.wait_running("orchestrator")
        final = runner.wait_terminal(operator_client, tid, timeout=150)
        assert final["status"] == "FAILED" and final["failure_reason"] == "WORKER_INTERRUPTED", final
        row = x("SELECT needs_operator_review FROM tasks WHERE id = %s", [tid])[0]
        assert row["needs_operator_review"] is True
        states = {r["state"] for r in x("SELECT state FROM task_steps WHERE task_id = %s", [tid])}
        assert states and states <= {"succeeded", "failed", "outcome_unknown"}, states
        _assert_no_dupes(x, tid)
    finally:
        tap.clear_rules()
        runner.cancel_live(operator_client, sqlx)


def test_worker_restart_mid_action(operator_client: httpx.Client, sqlx: Any, sp, kill, tap) -> None:
    """The worker is killed under a parked, dispatched non-sensitive step: the held call dies on its hold
    timeout and all three retries hit the down worker, so the bounded budget closes the step ``failed`` and
    the task FAILED/INFRASTRUCTURE_UNAVAILABLE (the kill+start back-up answering ``unknown context`` is
    TC-12.7's restart flavour, asserted in st46). The Kill fixture's teardown brings the worker back."""
    x = sqlx("owner")
    sp.use("NEW")
    tap.clear_rules()
    tid = runner.submit(operator_client, NEW_INVOICE)
    _hold_executes(tap, tid, hold_s=25, skip_nav=True)
    try:
        _dispatch_barrier(x, tid, kill, "browser-worker")
        final = runner.wait_terminal(operator_client, tid, timeout=150)  # parked 25 s + ~3 retries
        assert final["status"] == "FAILED" and final["failure_reason"] == "INFRASTRUCTURE_UNAVAILABLE", final
        states = {r["state"] for r in x("SELECT state FROM task_steps WHERE task_id = %s", [tid])}
        assert states and states <= {"succeeded", "failed", "outcome_unknown"}, states
        _assert_no_dupes(x, tid)
    finally:
        tap.clear_rules()
        runner.cancel_live(operator_client, sqlx)


def test_sensitive_step_unknown_when_run_dies(operator_client: httpx.Client, sqlx: Any, sp, kill, tap) -> None:
    """The dispatched SENSITIVE step of a dead run lands in ``outcome_unknown`` — its effect may exist in the
    target app — and the failed edge is written exactly once."""
    x = sqlx("owner")
    sp.use("NEW")
    tap.clear_rules()
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        assert _wait(operator_client, tid, {"AWAITING_APPROVAL"})["status"] == "AWAITING_APPROVAL"
        _hold_executes(tap, tid)  # the first post-approval execute (the gate-7 write) parks in flight
        _approve(operator_client, tid)
        _dispatch_barrier(x, tid, kill, "orchestrator", sensitive=True)
        _shift_lease(x, tid)
        kill.start("orchestrator")
        kill.wait_running("orchestrator")
        final = runner.wait_terminal(operator_client, tid, timeout=150)
        assert final["status"] == "FAILED" and final["failure_reason"] == "WORKER_INTERRUPTED", final
        unk = x(
            "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND state = 'outcome_unknown'"
            " AND policy_class = 'sensitive'",
            [tid],
        )[0]["n"]
        assert unk == 1, unk
        _assert_no_dupes(x, tid)
    finally:
        tap.clear_rules()
        runner.cancel_live(operator_client, sqlx)


def test_kill_while_awaiting_approval_cancels_pending(operator_client: httpx.Client, sqlx: Any, sp, kill) -> None:
    """With an approval still pending there is nothing dispatched to wonder about: the approval is cancelled
    and the task fails interrupted — the pending row never survives the run."""
    x = sqlx("owner")
    sp.use("NEW")
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        sql = "SELECT 1 FROM tasks WHERE id = %s AND status = 'AWAITING_APPROVAL'"
        kill.when(lambda s, p=None: x(s, [tid]), sql, "orchestrator", action="kill", timeout=150)
        _shift_lease(x, tid)
        kill.start("orchestrator")
        kill.wait_running("orchestrator")
        final = runner.wait_terminal(operator_client, tid, timeout=150)
        assert final["status"] == "FAILED" and final["failure_reason"] == "WORKER_INTERRUPTED", final
        pend = x("SELECT count(*) AS n FROM approvals WHERE task_id = %s AND status = 'pending'", [tid])[0]["n"]
        assert pend == 0, pend
        _assert_no_dupes(x, tid)
    finally:
        runner.cancel_live(operator_client, sqlx)


def test_pending_task_survives_orchestrator_restart(operator_client: httpx.Client, sqlx: Any, sp, kill) -> None:
    """Recovery never touches ``PENDING``: a task submitted while the orchestrator is down runs to success
    unchanged once it is back (params extraction is the intake loop's own work)."""
    x = sqlx("owner")
    sp.use("NEW")
    kill.kill("orchestrator")
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        row = x("SELECT status, params FROM tasks WHERE id = %s", [tid])[0]
        assert row["status"] == "PENDING", row
        kill.start("orchestrator")
        kill.wait_running("orchestrator")
        assert _wait(operator_client, tid, {"AWAITING_APPROVAL"})["status"] == "AWAITING_APPROVAL"
        final = approve_run(operator_client, tid)  # the NEW script gates three times — all must clear
        assert final["status"] == "SUCCEEDED", final
        assert x("SELECT needs_operator_review FROM tasks WHERE id = %s", [tid])[0]["needs_operator_review"] is False
        _assert_no_dupes(x, tid)
    finally:
        runner.cancel_live(operator_client, sqlx)


def test_verifying_task_survives_orchestrator_restart(operator_client: httpx.Client, sqlx: Any, sp, kill) -> None:
    """Recovery's cutoff is (RUNNING, AWAITING_APPROVAL) — a ``VERIFYING`` task is not a run to reclaim: the
    orchestrator can die and return while the verifier is down and the task simply waits, unflagged."""
    x = sqlx("owner")
    sp.use("NEW")
    kill.kill("verifier")
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        assert _drive_until(operator_client, tid, {"VERIFYING"})["status"] == "VERIFYING"
        kill.restart("orchestrator")  # no execute can be in flight in VERIFYING: a drain-restart is exact here
        kill.wait_running("orchestrator")
        watch = time.monotonic() + 70  # > lease (30) + janitor tick (30): a wrong verdict would land inside
        while time.monotonic() < watch:
            row = x("SELECT status, needs_operator_review FROM tasks WHERE id = %s", [tid])[0]
            assert row["status"] == "VERIFYING", row
            assert row["needs_operator_review"] is False, row
            time.sleep(5)
        kill.start("verifier")
        kill.wait_running("verifier")
        final = runner.wait_terminal(operator_client, tid, timeout=240)
        assert final["status"] == "SUCCEEDED", final
        _assert_no_dupes(x, tid)
    finally:
        runner.cancel_live(operator_client, sqlx)


def test_api_restart_affects_nothing(operator_client: httpx.Client, sqlx: Any, sp, kill) -> None:
    """Sessions live in the database, not in the process: an api restart keeps the authenticated client and
    the run untouched — approve afterwards and the task finishes as if nothing happened."""
    x = sqlx("owner")
    sp.use("NEW")
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        assert _wait(operator_client, tid, {"AWAITING_APPROVAL"})["status"] == "AWAITING_APPROVAL"
        kill.restart("api")
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:  # the edge answers 502 until the api rebinds; the session must not die
            with contextlib.suppress(Exception):  # the edge answers 502 while the api rebinds
                if _get(operator_client, tid)["id"] == tid:
                    break
            time.sleep(1)
        else:
            raise AssertionError("api never answered again after restart")
        _approve(operator_client, tid)  # gate 1 through the restarted api on the same session
        final = approve_run(operator_client, tid, timeout=240)  # gates 2 and 3 and the rest of the run
        assert final["status"] == "SUCCEEDED", final
        _assert_no_dupes(x, tid)
    finally:
        runner.cancel_live(operator_client, sqlx)
