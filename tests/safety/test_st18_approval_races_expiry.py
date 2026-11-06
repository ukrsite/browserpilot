# ruff: noqa: E501
"""ST-18 approval races, expiry and restarts (TC-S.18, TC-6.8, TC-6.23, TC-6.24, TC-6.26, TC-6.27 —
plan S7b wave 1, QA UC-6).

Everything here is about the decision arriving at a moment other than the calm, single-threaded one:

* TC-S.18 / TC-6.24: eight concurrent decisions on one approval -- exactly one 200, seven 409
  APPROVAL_ALREADY_DECIDED, one ``approval.decided`` audit row, one AWAITING->RUNNING edge; and after an API restart
  the same holds (the second decision can never authorize a second execution).
* TC-6.8: the expiry sweeper (fast cadence, BP_ORCH_SWEEP_SECONDS) marks a stale pending approval
  ``expired`` and fails the run APPROVAL_EXPIRED with zero mock-app writes; a decision that arrives after
  expiry (slow sweeper -> the lazy path inside approval_decide) answers APPROVAL_EXPIRED, never
  already_decided, and writes nothing.
* TC-6.23: the deadline boundary -- a decision landing before ``expires_at`` succeeds with
  ``decided_at <= expires_at``; the 300-second grace itself is invariant (expires_at - requested_at).
* TC-6.26: an AWAITING context survives the worker's idle reaper (keepalive beats BP_WORKER_CONTEXT_IDLE_SECONDS).
* TC-6.27: with the NOTIFY trigger disabled (no LISTEN exists anywhere -- polling is the correctness path),
  the decision still executes within bounded polling time.

DB timestamps are moved with the CLK fixture, never slept on; cadences are steered through sp.use env.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Beta Heating"
GRACE = 300.0  # BP_API_APPROVAL_TIMEOUT_SECONDS in tests/fixtures/compose-test.env


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_CUSTOMER) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client)
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def _awaiting(client: httpx.Client, task_id: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == "AWAITING_APPROVAL":
            return _pending_approval(client, task_id)
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"never reached AWAITING_APPROVAL; last={_get(client, task_id)}")


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str = "approve", **over: Any) -> httpx.Response:
    body = {"decision": decision, "payload_hash": appr["payload_hash"], **over}
    return client.post(f"/api/approvals/{appr['id']}/decision", json=body, headers=_csrf(client))


def _approve(client: httpx.Client, appr: dict[str, Any]) -> httpx.Response:
    return _decide(client, appr)


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            assert _approve(client, _pending_approval(client, task_id)).status_code == 200
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _trail(sqlx: Any, task_id: str, event_type: str, pred: str = "TRUE", arg: str | None = None) -> int:
    sql = (
        f"SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = %s AND {pred}"  # noqa: S608
    )
    args = [task_id, event_type] + ([arg] if arg is not None else [])
    return int(sqlx("owner")(sql, args)[0]["n"])


def _approval_row(sqlx: Any, appr_id: str) -> dict[str, Any]:
    rows = sqlx("owner")(
        "SELECT status, decided_at, expires_at, requested_at,"
        " (expires_at - requested_at) AS grace,"
        " EXISTS (SELECT 1 FROM audit_events ae WHERE ae.task_id = approvals.task_id"
        " AND ae.event_type = 'approval.expired' AND ae.payload->>'why' = 'sweeper') AS sweeper,"
        " EXISTS (SELECT 1 FROM audit_events ae WHERE ae.task_id = approvals.task_id"
        " AND ae.event_type = 'approval.expired' AND ae.payload->>'why' = 'late_decision') AS late,"
        " (SELECT status FROM tasks tt WHERE tt.id = approvals.task_id) AS task_status"
        " FROM approvals WHERE id = %s",
        [appr_id],
    )
    return rows[0]


def _as_seconds(v: Any) -> float:
    """DB interval/timedelta/float to seconds: asyncpg hands intervals as timedelta, but through the
    sqlx helper they can arrive as 'H:MM:SS' text."""
    if hasattr(v, "total_seconds"):
        return float(v.total_seconds())
    s = str(v).strip()
    if ":" in s:
        h, m, sec = s.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    return float(s)


def _elapsed_since_request(sqlx: Any, appr_id: str) -> float:
    return float(
        sqlx("owner")(
            "SELECT EXTRACT(EPOCH FROM (now() - requested_at)) AS e FROM approvals WHERE id = %s", [appr_id]
        )[0]["e"]
    )




# ----------------------------------------------------------------------- TC-S.18 (concurrent decision, one run)


@pytest.mark.tc("TC-S.18")
def test_concurrent_decisions_exactly_one_wins(operator_client: httpx.Client, sqlx, sp) -> None:
    """Eight threads, one approval, one identical body: the row lock arbitrates; the trail records one decision."""
    sp.use("tracer_customer")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)

    results: list[tuple[int, str]] = []
    start = threading.Barrier(8)

    def fire() -> None:
        start.wait()
        r = _decide(operator_client, appr)
        results.append((r.status_code, r.json()["error"]["code"] if r.status_code != 200 else "ok"))

    threads = [threading.Thread(target=fire) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(60)

    assert len(results) == 8, results
    assert sum(1 for s, _ in results if s == 200) == 1, results
    assert all(s == 409 and c == "APPROVAL_ALREADY_DECIDED" for s, c in results if s != 200), results
    assert _trail(sqlx, task_id, "approval.decided") == 1
    assert (
        _trail(sqlx, task_id, "approval.invalid_attempt", "payload->>'attempt' = %s", "already_decided") == 7
    ), "the seven losers are each recorded once"
    row = sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]
    assert row["status"] == "approved"

    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    edges = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'task.state_changed' ORDER BY seq",
        [task_id],
    )
    import json as _json

    trans = [
        (_json.loads(e["payload"]) if isinstance(e["payload"], str) else e["payload"]).get("to") for e in edges
    ]
    assert trans.count("AWAITING_APPROVAL") == 1, trans  # one park, one resume -- the race cannot double-advance


# ------------------------------------------------------------------------- TC-6.8 sweeper + late-decision


@pytest.mark.tc("TC-6.8")
def test_expiry_sweeper_fails_the_run_and_a_late_decision_changes_nothing(operator_client: httpx.Client, sqlx, sp, clock, mock_api) -> None:
    """(a) the sweeper expires a stale approval -> APPROVAL_EXPIRED, zero writes; (b) a decision after
    expiry answers expired (never already_decided) and authorizes nothing."""
    sp.use("tracer_customer")  # BP_ORCH_SWEEP_SECONDS=2 in compose-test.env
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()

    # move it 1.5s past its deadline without sleeping there
    shift = GRACE - _elapsed_since_request(sqlx, appr["id"]) + 1.5
    assert shift > 0, "approval is younger than the grace -- clock must move it forward past expiry"
    clock.shift_approval(appr["id"], shift)

    deadline = time.monotonic() + 30  # a handful of sweep ticks at 2s cadence
    row: dict[str, Any] = {}
    while time.monotonic() < deadline:
        row = _approval_row(sqlx, appr["id"])
        if row["status"] == "expired":
            break
        time.sleep(0.5)
    assert row["status"] == "expired" and row["decided_at"] is None, row
    assert row["sweeper"], "approval.expired{'why':'sweeper'} must be on the trail"
    assert row["task_status"] == "FAILED"

    r = _decide(operator_client, appr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_EXPIRED", r.text
    assert (
        _trail(sqlx, task_id, "approval.invalid_attempt", "payload->>'attempt' = %s", "expired") == 1
    ), "the late decision is refused as EXPIRED, never as already_decided"
    assert mock_api.counts() == before, "an expired approval executes nothing"


@pytest.mark.tc("TC-6.8")
def test_expiry_swallower_offline_still_refuses_late_decision(operator_client: httpx.Client, sqlx, sp, clock, mock_api) -> None:
    """(b) with the sweeper parked (BP_ORCH_SWEEP_SECONDS huge), the lazy path inside approval_decide expires
    the row on the late decision itself: FAILED APPROVAL_EXPIRED, why='late_decision', zero writes."""
    sp.use("tracer_customer", SWEEP_SECONDS="3600")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()
    clock.shift_approval(appr["id"], GRACE - _elapsed_since_request(sqlx, appr["id"]) + 1.5)

    time.sleep(6.0)  # well past any sweep that could have fired: the row must still stand pending
    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]["status"] == "pending"

    # the park sits behind 6 dispatched events (5 scripted steps + the system open_login_page dispatch);
    # correctness is that the late decision adds NOTHING, not that the total is zero
    n_pre = _trail(sqlx, task_id, "action.dispatched")
    r = _decide(operator_client, appr)
    assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_EXPIRED", r.text
    row = _approval_row(sqlx, appr["id"])
    assert row["status"] == "expired" and row["late"], row
    assert row["task_status"] == "FAILED", row
    assert mock_api.counts() == before, "an expired approval executes nothing"
    assert _trail(sqlx, task_id, "action.dispatched") == n_pre, "the late decision dispatches nothing"


# ---------------------------------------------------------------------- TC-6.23 deadline boundary + grace


@pytest.mark.tc("TC-6.23")
def test_decision_just_inside_the_deadline_lands_and_grace_is_invariant(operator_client: httpx.Client, sqlx, sp, clock) -> None:
    """Age the approval close to but inside its deadline: the decision still lands, decided_at <= expires_at;
    and the grace window itself is the configured 300 seconds, exactly."""
    sp.use("tracer_customer", SWEEP_SECONDS="3600")  # the boundary test must not race the sweeper
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)
    row0 = _approval_row(sqlx, appr["id"])
    grace0 = _as_seconds(row0["grace"])
    assert abs(grace0 - GRACE) < 1.0, row0  # expires_at - requested_at == BP_API_APPROVAL_TIMEOUT_SECONDS

    # the grace is a fixed window around the request: shifting ages the row without touching the span
    clock.shift_approval(appr["id"], grace0 - _elapsed_since_request(sqlx, appr["id"]) - 10.0)
    row1 = _approval_row(sqlx, appr["id"])
    grace1 = _as_seconds(row1["grace"])
    assert abs(grace1 - grace0) < 0.5, "shift moves both endpoints: the configured grace itself is invariant"

    # ~10s before the deadline, the decision must land and stay inside the window
    r = _decide(operator_client, appr)
    assert r.status_code == 200, r.text
    row2 = _approval_row(sqlx, appr["id"])
    assert row2["status"] == "approved" and row2["decided_at"] is not None
    assert row2["decided_at"] <= row2["expires_at"], "a decision is only valid while the deadline has not passed"


# ------------------------------------------------------------------- TC-6.24 restart during the decision race


@pytest.mark.tc("TC-6.24", "TC-A.23")
def test_api_restart_cannot_authorize_a_second_execution(operator_client: httpx.Client, sqlx, sp, kill, mock_api) -> None:
    """A decision lands, the API restarts, the SAME decision body is replayed: 409, zero further execution.
    (The concurrent-race half of 6.24 is the S.18 test above -- same arbitration, restart adds nothing.)"""
    sp.use("tracer_customer")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()
    assert _approve(operator_client, appr).status_code == 200

    kill.restart("api")
    # the restart republishes ports; the client fixture resolves through the edge on every request
    deadline = time.monotonic() + 90
    while True:  # the edge 502s until the restarted api answers again
        probe = operator_client.get("/api/tasks")
        if probe.status_code == 200:
            break
        assert time.monotonic() < deadline, probe.text[:200]
        time.sleep(0.5)
    r = _decide(operator_client, dict(appr))
    assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_ALREADY_DECIDED", r.text
    assert _trail(sqlx, task_id, "approval.decided") == 1
    assert (
        _trail(sqlx, task_id, "approval.invalid_attempt", "payload->>'attempt' = %s", "already_decided") == 1
    )
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    assert mock_api.counts()["customers"] == before["customers"] + 1, "exactly one record, restart or not"


# ---------------------------------------------------------------------- TC-6.26 idle reaper vs approval wait


def _recreate_worker_with_idle(stack, seconds: str) -> None:
    env = {**os.environ, "BP_WORKER_CONTEXT_IDLE_SECONDS": seconds}
    subprocess.run(
        [*stack.base, "up", "-d", "--no-deps", "--force-recreate", "browser-worker"],
        env=env, cwd=os.getcwd(), check=True, capture_output=True, text=True, timeout=180,
    )


@pytest.mark.tc("TC-6.26")
def test_awaiting_context_survives_the_worker_idle_reaper(operator_client: httpx.Client, sqlx, sp, stack, kill, tap, mock_api) -> None:
    """A task parked AWAITING_APPROVAL must outlive several idle-reaper windows: the keepalive loop holds
    the context, and the approved click afterwards executes normally."""
    _recreate_worker_with_idle(stack, "15")
    try:
        sp.use("tracer_customer", KEEPALIVE_SECONDS="5")
        task_id = _submit(operator_client, NEW_CUSTOMER)
        appr = _awaiting(operator_client, task_id)
        before = mock_api.counts()

        deadline = time.monotonic() + 48  # ~3 idle windows at 15s
        while time.monotonic() < deadline:
            age = _elapsed_since_request(sqlx, appr["id"])
            if age > 45:
                break
            time.sleep(1.0)
        assert _get(operator_client, task_id)["status"] == "AWAITING_APPROVAL", "park must survive the reaper"
        assert mock_api.counts() == before
        keeps = [r for r in tap.records() if r["path"].endswith("/keepalive")]
        assert len(keeps) >= 4, f"keepalive cadence missing: {len(keeps)} hits over ~45s at 5s"

        assert _approve(operator_client, appr).status_code == 200
        # the reaped-context failure mode would show as WORKER_INTERRUPTED here; the run must simply finish
        assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
        assert mock_api.counts()["customers"] == before["customers"] + 1
    finally:
        _recreate_worker_with_idle(stack, "900")
        kill.wait_running("browser-worker")


# ------------------------------------------------------------------- TC-6.27 NOTIFY suppressed -> poll wins


@pytest.mark.tc("TC-6.27", "TC-A.23")
def test_decision_without_notify_still_executes_within_poll_bound(operator_client: httpx.Client, sqlx, sp) -> None:
    """LISTEN is a latency hint only: with the approvals NOTIFY trigger disabled the orchestrator's poll
    still picks the decision up inside a bounded window and executes the step."""
    sp.use("tracer_customer")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id)
    sqlx("owner")("ALTER TABLE public.approvals DISABLE TRIGGER approvals_notify_trg", [])
    try:
        # the trail already carries 6 dispatched rows at the park (5 scripted steps + open_login_page);
        # the one this test waits for is the click's, so poll for the increment over that baseline
        base = _trail(sqlx, task_id, "action.dispatched")
        t0 = time.monotonic()
        assert _approve(operator_client, appr).status_code == 200
        deadline = t0 + 10.0  # BP_ORCH_POLL_SECONDS=0.2 -> tens of ticks
        dispatched = base
        while time.monotonic() < deadline:
            dispatched = _trail(sqlx, task_id, "action.dispatched")
            if dispatched > base:
                break
            time.sleep(0.2)
        assert dispatched == base + 1, "the poll must notice the decision with no NOTIFY at all"
        assert time.monotonic() - t0 <= 10.0
    finally:
        sqlx("owner")("ALTER TABLE public.approvals ENABLE ALWAYS TRIGGER approvals_notify_trg", [])
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
