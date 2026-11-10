# ruff: noqa: E501
"""ST-46 / TC-12.1 + 12.3 + 12.7 + 12.8 + 12.9 + 12.13 + 12.15 + 12.16 + 12.20 + TC-N.9 + TC-S.46 (QA UC-12; NFR-9, SI-20).

Fail-safe restart: nothing resumes, nothing re-fires. An orchestrator killed mid-run fails its task
``WORKER_INTERRUPTED`` (immediately at startup when the lease already expired, otherwise at lease expiry through
the janitor -- within the TC-N.9 bounds), flags it for review and closes the worker context; a worker restarted
under a parked run yields ``unknown context`` on the very next RPC -- no recreation, no re-login, no resume; a
worker lost while ``AWAITING_APPROVAL`` is caught by the keep-alive, cancelling the approval; ``VERIFYING`` is
untouched by orchestrator and worker restarts (the verifier re-runs); ``PENDING`` is untouched (intake re-runs);
a pure api restart changes nothing. Postgres down mid-run: zero executes, ``/ready`` 503, and the lease clock
still decides the outcome after recovery. Every run here ends by the DB's own transitions -- asserted on rows,
audit payloads and TAP traffic.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Gamma Roofs"
ACTION_SUFFIXES = ("/execute", "/login", "/find_records", "/snapshot", "/describe_submit")

def params(customer: str) -> dict[str, Any]:
    return {
        "requested_scope": "customer",
        "customer": {"name": customer},
        "job": None,
        "invoice": None,
        "unsupported_intent": None,
    }


PARAMS = params("Gamma Roofs")

# a customer create plus a JOB create: both are sensitive, both are legal -- a second customer create would be
# policy-rejected (per-kind cap and the zero-match lookup rule in domain/policy.py), so the dual-sensitive
# scripts in this file ride scope=job (TC-12.3).
JOB_PARAMS: dict[str, Any] = {
    "requested_scope": "job",
    "customer": {"name": "Gamma Roofs"},
    "job": {"description": "roof inspection"},
    "invoice": None,
    "unsupported_intent": None,
}

LOGIN_STEPS: list[dict[str, Any]] = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


def script(
    barrier_at: int | None = None,
    barrier: str | None = None,
    sensitive: bool = True,
    customer: str = "Gamma Roofs",
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
        {
            "emit": {
                "type": "click",
                "target": {"role": "button", "name": "Create customer"},
                **({"rationale": "sensitive submit"} if sensitive else {}),
            }
        },
        {"emit": {"type": "finish", "outcome": "completed", "summary": f"Created customer {customer}."}},
    ]
    if barrier_at is not None and barrier is not None:
        steps[barrier_at]["barrier"] = barrier
    return {"name": "s7b-st46", "extract_params": params(customer), "steps": steps, "faults": []}


# finish-parked script: VERIFYING is entered the moment the barrier releases and the finish is processed, and a
# stopped verifier holds it there -- the deterministic window 12.15/12.20 need.
FINISH_PARKED = script(barrier_at=6, barrier="st46-finish")
# a non-sensitive click script: for 12.1 the kill must land with NO sensitive dispatch pending
PLAIN_NAV = script(barrier_at=3, barrier="st121-nav", sensitive=False)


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


def _wait_terminal(client: httpx.Client, task_id: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached a terminal state; last={_get(client, task_id)}")


def _await_status(client: httpx.Client, task_id: str, want: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == want:
            return
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached {want}; last={_get(client, task_id)}")


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def _approve(client: httpx.Client, appr: dict[str, Any]) -> httpx.Response:
    return client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str) -> httpx.Response:
    return client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": decision, "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )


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


def _audit(sqlx, task_id: str, event_type: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = %s ORDER BY seq",
        [task_id, event_type],
    )


def _steps(sqlx, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, state FROM task_steps WHERE task_id = %s ORDER BY seq", [task_id]
    )


def _executes(tap, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and any(rec["path"].endswith(f"/{task_id}{s}") for s in ACTION_SUFFIXES)
    ]


def _login_posts(tap) -> list[dict[str, Any]]:
    """Login attempts as this stack can observe them: TAP proxies only orchestrator->worker RPCs (the browser's
    POST /app/login never traverses it), so a script-level login is the execute RPC carrying the password
    value_ref, and an orchestrator re-login is the worker ``login`` RPC."""
    out = []
    for r in tap.records():
        if r["method"] != "POST" or "/v1/contexts/" not in r["path"]:
            continue
        if r["path"].endswith("/login") or (
            r["path"].endswith("/execute") and "mock_app_password" in str(r.get("request_body") or "")
        ):
            out.append(r)
    return out


def _api_status(stack, path: str = "/ready") -> int | None:
    """Answer code of an api endpoint read INSIDE the api container. The api publishes no host port by design
    (the stack publishes only frontend, mock-app, tap and wire-mock; the api is host-visible solely through
    the frontend's same-origin /api rewrite), so host_port("api:8000") can never resolve. Exec-ing python in the container observes
    /health and /ready without changing the network topology. None = container down or not yet bound."""
    code = (
        "import urllib.request as u, urllib.error as e\n"
        f"try:\n    print(u.urlopen('http://127.0.0.1:8000{path}', timeout=3).status)\n"
        "except e.HTTPError as x:\n    print(x.code)\n"
        "except Exception:\n    print('down')"
    )
    proc = stack.run("exec", "-T", "api", "python", "-c", code, check=False)
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if proc.returncode != 0 or not lines:
        return None
    v = lines[-1]
    return int(v) if v.isdigit() else None


def _wait_ready(stack, svc: str = "api", path: str = "/ready", timeout: float = 90) -> None:
    """kill.py's restart() does not wait for readiness: poll the api's /ready from inside the container
    until it answers 200 (a 503 would mean the api is up but the DB is unreachable)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _api_status(stack, path) == 200:
            return
        time.sleep(0.5)
    raise AssertionError(f"{svc} never answered 200 on {path}")


def _context_gone(stack, task_id: str, timeout: float = 90) -> None:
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


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-12.1", "TC-N.9", "TC-S.46")
def test_st46_kill_during_running(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill, barriers) -> None:
    barriers.reset("st121-nav")
    sp.custom(PLAIN_NAV, name="st121")
    sp.use("st121", LEASE_TTL_SECONDS="4", JANITOR_SECONDS="2")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = _submit(operator_client)
    barriers.wait("st121-nav")
    t0 = time.monotonic()
    kill.kill("orchestrator")  # SIGKILL: the crash path TC-12.1 names, not a graceful SIGTERM shutdown
    kill.start("orchestrator")
    t = _wait_terminal(operator_client, tid, timeout=30)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert t["needs_operator_review"] is True, t
    assert time.monotonic() - t0 < 15.0, "test-config bound: kill to WORKER_INTERRUPTED within 15 s (TC-N.9)"
    edges = _audit(sqlx, tid, "task.state_changed")
    trig = {(e["payload"] if isinstance(e["payload"], dict) else {}).get("trigger") for e in edges}
    assert edges and trig & {"janitor", "startup_recovery"}, trig
    assert _audit(sqlx, tid, "task.flagged_for_review"), "review flag must be audited"
    # nothing resumed: the PARKED step (index 3: the navigate to /app/customers/new) never dispatched.
    # Login steps 0-2 legitimately dispatched BEFORE the park -- what must be absent is any customers-path action.
    dispatched = _audit(sqlx, tid, "action.dispatched")
    resumed = [e for e in dispatched if "customers" in str(e["payload"])]
    assert resumed == [], f"the parked customers navigation must never dispatch: {resumed}"
    assert sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [tid])[0]["n"] == 0
    assert mock_api.counts()["customers"] == before
    _context_gone(stack, tid)


@pytest.mark.tc("TC-12.3", "TC-S.46")
def test_st46_records_and_unknown_step_survive_the_kill(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill
) -> None:
    """TC-12.3: killed with a SECOND sensitive execute in flight, after the first approved create was already
    recorded. The task detail still lists the pre-interruption record from ``task_records`` and shows the
    ``outcome_unknown`` step with its approved payload -- no reconcile output, and the record the late click
    produced in the mock app is never claimed by the task.

    The second sensitive is a JOB create, not a repeat customer: the policy's per-kind cap and the zero-match
    lookup rule reject a second customer create out of one task (domain/policy.py), so the script rides
    scope=job -- both creates are legal, both are sensitive, and only the customer is recorded before the park.

    The park point is the second sensitive click's OWN approval (the run idles in AWAITING_APPROVAL, holding no
    lease): parking the provider at a barrier instead would freeze the event loop mid-poll -- heartbeat writes
    included -- and the widened lease races would requeue the task out from under the test. The loop writes the
    first create's task_record before it proposes the next step, so a visible PENDING approval #2 already proves
    the record landed before the park."""
    steps: list[dict[str, Any]] = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Gamma Roofs"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "roof inspection"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive"}},
    ]
    sp.custom({"name": "st123", "extract_params": JOB_PARAMS, "steps": steps, "faults": []}, name="st123")
    # No widened lease race: the park point is an AWAITING_APPROVAL that holds no lease, and the post-kill
    # terminalization is startup_recovery's job (fail-safe restart), not the janitor's -- a TTL below the
    # heartbeat interval would only make every approval-resume claim race the janitor.
    sp.use("st123", WORKER_TIMEOUT_SECONDS="30")
    tap.clear()
    counts0 = mock_api.counts()  # reset re-seeds: the invariant is the DELTAS this run creates
    tid = _submit(operator_client)
    assert _approve(operator_client, _pending_approval(operator_client, tid)).status_code == 200
    try:
        appr2 = _pending_approval(operator_client, tid)  # parks on the second sensitive click's proposal
    except AssertionError as exc:
        steps_now = sqlx("owner")(
            "SELECT seq, action_type, state FROM task_steps WHERE task_id = %s ORDER BY seq", [tid]
        )
        raise AssertionError(f"no second approval; task={_get(operator_client, tid)} steps={steps_now}") from exc
    assert int(sqlx("owner")(
        "SELECT count(*) AS n FROM task_records WHERE task_id = %s", [tid]
    )[0]["n"]) == 1, "the first create must already be recorded when the second approval exists"
    tap.inject(f"/v1/contexts/{tid}/execute", "delay", delay_ms=9000)  # only the job click's execute remains
    assert _approve(operator_client, appr2).status_code == 200
    # wait until the SECOND sensitive step itself is dispatched (login/nav/fill dispatches are indistinguishable
    # by count), then kill the orchestrator while that execute is held by the TAP delay
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        rows = sqlx("owner")(
            "SELECT state FROM task_steps WHERE task_id = %s AND policy_class = 'sensitive'"
            " ORDER BY seq DESC LIMIT 1",
            [tid],
        )
        if rows and rows[0]["state"] == "dispatched":
            break
        time.sleep(0.2)
    else:
        raise AssertionError("second sensitive step never dispatched")
    kill.kill("orchestrator")  # crash semantics: the execute is in flight when the process dies
    kill.start("orchestrator")
    t = _wait_terminal(operator_client, tid, timeout=60)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert t["needs_operator_review"] is True, t
    assert [r["kind"] for r in t["created_records"]] == ["customer"], t
    assert len(t["created_records"]) == 1, "only the PRE-interruption record is listed"
    st = sqlx("owner")(
        "SELECT state FROM task_steps WHERE task_id = %s AND action_type = 'click' ORDER BY seq", [tid]
    )
    assert st[-1]["state"] == "outcome_unknown", st
    appr = sqlx("owner")(
        "SELECT a.status FROM approvals a JOIN task_steps s ON a.step_id = s.id"
        " WHERE s.task_id = %s AND s.state = 'outcome_unknown'",
        [tid],
    )
    assert appr and appr[0]["status"] == "approved", "the unknown step reports its APPROVED payload"
    time.sleep(10.0)  # the delayed job click lands in the mock app AFTER the task died
    late = mock_api.counts()
    assert late["customers"] == counts0["customers"] + 1, "the approved customer create landed"
    assert late["jobs"] == counts0["jobs"] + 1, "the late job create landed in the app but is never claimed"
    assert int(sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [tid])[0]["n"]) == 1
    import json as _json

    assert "reconcile" not in _json.dumps(t).lower(), "no reconcile output (deferred post-MVP, 2.12)"
    tap.clear_rules()


@pytest.mark.tc("TC-12.7", "TC-S.46")
def test_st46_worker_restart_gives_unknown_context(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill, barriers) -> None:
    """TC-12.7: restart the browser worker mid-run. The next RPC answers ``unknown context`` -- WORKER_INTERRUPTED
    with review; no context recreation, no re-login (login POSTs stay at 1), no resume, no extra record."""
    barriers.reset("st127-nav")
    sp.custom(script(barrier_at=3, barrier="st127-nav", sensitive=False), name="st127")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = _submit(operator_client)
    barriers.wait("st127-nav")
    kill.restart("browser-worker")
    barriers.go("st127-nav")
    t = _wait_terminal(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert t["needs_operator_review"] is True, t
    assert len(_login_posts(tap)) == 1, "unknown context must never trigger a re-login or resume"
    assert mock_api.counts()["customers"] == before


@pytest.mark.tc("TC-12.13", "TC-S.46", "TC-A.23")
def test_st46_awaiting_worker_loss_cancels_approval(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill) -> None:
    """TC-12.13(a): worker restarted while the run parks AWAITING_APPROVAL. The keep-alive hits
    ``unknown context``: task FAILED/WORKER_INTERRUPTED with review, the PENDING approval ``cancelled``
    (audited), no step flagged, and a late decision is a 409 that executes nothing."""
    sp.custom(script(), name="st1213")
    sp.use("st1213", KEEPALIVE_SECONDS="5", JANITOR_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = _submit(operator_client)
    appr = _pending_approval(operator_client, tid)
    kill.restart("browser-worker")
    t = _wait_terminal(operator_client, tid, timeout=60)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert t["needs_operator_review"] is True, t
    row = sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]
    assert row["status"] == "cancelled", row
    assert _audit(sqlx, tid, "approval.cancelled"), "the cancellation must be on the trail"
    assert [s for s in _steps(sqlx, tid) if s["state"] == "outcome_unknown"] == [], "12.13: no step flagged"
    r = _decide(operator_client, appr, "approve")
    assert r.status_code == 409, r.text
    assert mock_api.counts()["customers"] == before


@pytest.mark.tc("TC-12.13", "TC-S.46")
def test_st46_awaiting_orchestrator_restart_same_fate(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill) -> None:
    """TC-12.13(b): the same park, but the ORCHESTRATOR restarts -- identical terminal shape: cancelled approval,
    WORKER_INTERRUPTED, late decision 409, zero execution."""
    sp.custom(script(), name="st1213b")
    sp.use("st1213b", LEASE_TTL_SECONDS="6", JANITOR_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = _submit(operator_client)
    appr = _pending_approval(operator_client, tid)
    kill.kill("orchestrator")  # crash: startup_recovery/janitor must own the outcome, not a SIGTERM handler
    kill.start("orchestrator")
    t = _wait_terminal(operator_client, tid, timeout=30)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    row = sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]
    assert row["status"] == "cancelled", row
    assert _audit(sqlx, tid, "approval.cancelled")
    r = _decide(operator_client, appr, "approve")
    assert r.status_code == 409, r.text
    assert mock_api.counts()["customers"] == before


@pytest.mark.tc("TC-12.15", "TC-S.46")
def test_st46_verifying_unaffected_by_restarts(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill, barriers) -> None:
    """TC-12.15: hold a task in VERIFYING (verifier stopped at the finish barrier), restart the orchestrator AND
    the worker: VERIFYING stands -- the ONLY failure there is VERIFICATION_FAILED -- then the restarted verifier
    re-runs and the task SUCCEEDS with exactly one report."""
    barriers.reset("st46-finish")
    sp.custom(FINISH_PARKED, name="st1215")
    sp.use("st1215", LEASE_TTL_SECONDS="30", JANITOR_SECONDS="3")
    tap.clear()
    tid = _submit(operator_client)
    appr = _pending_approval(operator_client, tid)
    assert _approve(operator_client, appr).status_code == 200
    barriers.wait("st46-finish")
    kill.stop("verifier")
    barriers.go("st46-finish")  # finish lands -> VERIFYING; nothing polls it forward while the verifier is down
    _await_status(operator_client, tid, "VERIFYING")
    kill.restart("orchestrator")
    kill.restart("browser-worker")
    time.sleep(5.0)  # several janitor ticks: the fail-safe must ignore VERIFYING (NFR-9)
    assert _get(operator_client, tid)["status"] == "VERIFYING", "VERIFYING is unaffected by orch/worker restarts"
    kill.start("verifier")
    t = _wait_terminal(operator_client, tid, timeout=120)
    assert t["status"] == "SUCCEEDED", t
    n = sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [tid])[0]["n"]
    assert int(n) == 1, "the restarted verifier re-runs -- but exactly one report stands"


@pytest.mark.tc("TC-12.16", "TC-12.20", "TC-S.46")
def test_st46_api_restart_changes_nothing(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill) -> None:
    """TC-12.16: a pure api restart while a task parks AWAITING_APPROVAL: the approval and its deadline survive
    intact, the decision still works, and the run finishes normally."""
    sp.custom(script(), name="st1216")
    tap.clear()
    tid = _submit(operator_client)
    appr = _pending_approval(operator_client, tid)
    kill.restart("api")
    _wait_ready(stack, "api")  # the edge 502s until the restarted api binds: wait before the next client call
    again = _pending_approval(operator_client, tid)
    assert again["id"] == appr["id"] and again["status"] == "pending", again
    assert _approve(operator_client, again).status_code == 200
    assert _run_to_terminal(operator_client, tid)["status"] == "SUCCEEDED"


@pytest.mark.tc("TC-12.20", "TC-S.46")
def test_st46_pending_and_verifying_survive(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill, barriers) -> None:
    """TC-12.20: one PENDING task and one VERIFYING task across an orchestrator restart and an api restart:
    the PENDING task's intake simply re-runs (its first edge is PENDING->RUNNING, never FAILED), the VERIFYING
    task is untouched, and an api-only restart in the middle affects neither."""
    barriers.reset("st46-finish")
    sp.custom(FINISH_PARKED, name="st1220")
    sp.use("st1220", LEASE_TTL_SECONDS="30", JANITOR_SECONDS="3")
    tap.clear()
    # hold the scheduler so a submission sits PENDING, restart, let it run
    kill.stop("orchestrator")
    p = _submit(operator_client)
    assert _get(operator_client, p)["status"] == "PENDING"
    kill.start("orchestrator")
    kill.restart("api")  # api-only restart must disturb neither task
    _wait_ready(stack, "api")
    # p's run started with the intake re-run: approve its sensitive click, then release the finish barrier the
    # provider parked on mid-emit (the TC-12.15 choreography) -- without the release p idles RUNNING forever.
    assert _approve(operator_client, _pending_approval(operator_client, p)).status_code == 200
    barriers.wait("st46-finish")
    barriers.go("st46-finish")
    t = _run_to_terminal(operator_client, p)
    assert t["status"] == "SUCCEEDED", t
    edges = [
        ((e["payload"] if isinstance(e["payload"], dict) else {}).get("from"), (e["payload"] if isinstance(e["payload"], dict) else {}).get("to"))
        for e in _audit(sqlx, p, "task.state_changed")
    ]
    assert edges[0] == ("PENDING", "RUNNING"), f"intake re-ran into a failed start: {edges}"
    # and now a VERIFYING task across a second api restart -- re-arm the barrier first, p's release left .go set.
    # v creates a DIFFERENT customer: p already created "Gamma Roofs", and a second task creating the same name
    # is policy-rejected at its find_customer pre-step (zero-match rule, domain/policy.py), never reaching an
    # approval. sp.custom resets the env, so re-apply the lease/janitor tuning right after switching.
    barriers.reset("st46-finish")
    sp.custom(script(barrier_at=6, barrier="st46-finish", customer="Epsilon Roofs"), name="st1220v")
    sp.use("st1220v", LEASE_TTL_SECONDS="30", JANITOR_SECONDS="3")
    v = _submit(operator_client)
    appr = _pending_approval(operator_client, v)
    assert _approve(operator_client, appr).status_code == 200
    barriers.wait("st46-finish")
    kill.stop("verifier")
    barriers.go("st46-finish")
    _await_status(operator_client, v, "VERIFYING")
    kill.restart("api")
    _wait_ready(stack, "api")
    time.sleep(3.0)
    assert _get(operator_client, v)["status"] == "VERIFYING"
    kill.start("verifier")
    assert _run_to_terminal(operator_client, v)["status"] == "SUCCEEDED"


@pytest.mark.tc("TC-12.8", "TC-N.9")
def test_st46_postgres_outage_executes_nothing(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, kill, barriers) -> None:
    """TC-12.8: postgres stopped during a parked run. ``/ready`` answers 503 within the bound, ZERO further
    worker RPCs go out for the task while the DB cannot be written, and the outcome after recovery follows the
    restart rules -- here the lease expired during the outage, so: WORKER_INTERRUPTED with review, nothing
    executed after recovery."""
    barriers.reset("st128-nav")
    sp.custom(script(barrier_at=3, barrier="st128-nav", sensitive=False), name="st128")
    sp.use("st128", LEASE_TTL_SECONDS="8", JANITOR_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = _submit(operator_client)
    barriers.wait("st128-nav")
    executes_during = len(_executes(tap, tid))
    kill.stop("postgres")
    deadline = time.monotonic() + 30
    saw503 = False
    while time.monotonic() < deadline:
        if _api_status(stack) == 503:  # api process up, its DB check failing
            saw503 = True
            break
        time.sleep(0.5)
    assert saw503, "/ready must reflect the postgres outage within 30 s (NFR-15)"
    time.sleep(12.0)  # the outage spans the lease TTL: heartbeat writes cannot extend it
    assert len(_executes(tap, tid)) == executes_during, "no browser action while state cannot be persisted"
    kill.start("postgres")
    _wait_ready(stack, "api")  # api reconnects the moment the DB answers
    barriers.go("st128-nav")
    t = _wait_terminal(operator_client, tid, timeout=120)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert t["needs_operator_review"] is True, t
    assert mock_api.counts()["customers"] == before


@pytest.mark.tc("TC-12.9")
def test_st46_poll_advances_tasks_without_notify(operator_client: httpx.Client, sqlx, sp, stack) -> None:
    """TC-12.9: with the approvals NOTIFY trigger disabled (LISTEN/NOTIFY gone), submissions are unaffected and
    the scheduler poll still advances a new task; the decision is picked up by the poll within a bounded window."""
    sp.custom(script(), name="st129")
    sp.use("st129", POLL_SECONDS="2")
    sqlx("owner")("ALTER TABLE public.approvals DISABLE TRIGGER approvals_notify_trg", [])
    try:
        t0 = time.monotonic()
        tid = _submit(operator_client)
        appr = _pending_approval(operator_client, tid)  # submission + scheduler + agent loop: no NOTIFY needed
        assert _approve(operator_client, appr).status_code == 200
        _run_to_terminal(operator_client, tid)
        assert time.monotonic() - t0 < 180
    finally:
        sqlx("owner")("ALTER TABLE public.approvals ENABLE ALWAYS TRIGGER approvals_notify_trg", [])
