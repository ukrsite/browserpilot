# ruff: noqa: E501
"""Task edge flows (TC-2.12/2.13/2.17/2.21/2.22, TC-3.5/3.7/3.11, TC-8.9/8.12, TC-18.1-18.8/18.10 — plan S7b).

The orphaned slice-2/3/8/18 QA rows, re-homed to S7b by the wave-plan fix. Everything is asserted against DB
rows, audit events, TAP traffic and mock-app counts, never log lines. Three mechanics carry most of the
matrix:

* **intake fencing** (TC-2.x): the extraction lease lives in ``tasks.intake_lease_*``; a provider call parked
  at a barrier (``"barrier"`` fault, purpose ``param_extraction``) or sleeping past the fixed 30 s TTL with
  ``BP_ORCH_HEARTBEAT_SECONDS=600`` lets a second claim run, and every stale result dies at the fenced
  params write -- exactly one ``task.params_extracted`` audit means exactly one params write. A parked claim
  blocks its own instance (intake is sequential), so the two-claim rows scale to two orchestrator processes
  via ``up -d --scale`` with ``BP_ORCH_SCRIPT_PATH`` exported into the compose interpolation (restored in
  ``finally``).
* **error-class precedence** (TC-3/8/18): ``agent_loop._limits_hit`` ends a consecutive-cap hit as
  ``MOCK_APP_ERROR`` iff the last classified error starts with ``app_``, else CONSECUTIVE/INFRA;
  ``http_5xx`` faults, the unrecoverable needles and stale-reference invalid steps are the induction levers.
  The step that advances the consecutive counter OWNS the reported class (TC-3.5b): an invalid proposal
  sets ``last_error_class="validation"`` (it is that failure), an executed failure sets its error class, so
  a run mixing 5xx with invalid steps caps at CONSECUTIVE_FAILURES_EXCEEDED and only an all-app streak
  reports MOCK_APP_ERROR.
* **form rejections** (TC-18.1/18.3/18.6/18.10): a submit the app answers HTTP < 500 on the same form URL
  with a validation banner is a FAILED ``form_rejected`` step (worker/executor.py ``_record_effect``), and
  the worker waits for the submit's own response before reading the page (the re-render keeps the URL, so
  load-state alone can race the old document). The mock app validates job submissions SERVER-side only.

Noted once, here rather than in six places: the scripted provider cannot fabricate an end_turn with
assistant text or a ``stop_reason="length"`` (TC-8.9(3)/(4) use the nearest reproducible shapes -- an
``{}`` step end_turn and raw-text ``emit_raw`` proposals), and ``BP_ORCH_LEASE_TTL_SECONDS`` /
``BP_ORCH_WORKER_TIMEOUT_SECONDS`` are not interpolated by docker-compose.yml, so lease and RPC-timeout
rows steer with clock shifts, sleep/barrier faults and the fixed 60 s default instead of env overrides.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import SqlxError
from tests.fixtures.plugins.scripts import SCRIPTS_DIR

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
)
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
JOB_FORM = [
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new", "rationale": "open new-job form"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
]
INVOICE_FORM = [
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/invoices/new", "rationale": "open new-invoice form"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Job"}, "option": "$job_id"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Amount"}, "text": "450.00"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Currency"}, "option": "USD"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create invoice"}, "rationale": "sensitive submit"}},
]
STALE_CLICK = {"emit": {"type": "click", "target": "s0e99", "rationale": "stale reference"}}
FINISH = {"emit": {"type": "finish", "outcome": "completed", "summary": "Done."}}
EXTRACT_NEW = {
    "requested_scope": "invoice",
    "customer": {"name": "Beta Heating"},
    "job": {"description": "boiler repair"},
    "invoice": {"amount": "450.00", "currency": "USD"},
    "unsupported_intent": None,
}
EXTRACT_CUSTOMER = {**EXTRACT_NEW, "requested_scope": "customer", "job": None, "invoice": None}
EXTRACT_JOB = {**EXTRACT_NEW, "requested_scope": "job", "invoice": None}
CUSTOMER_SCOPE_SCRIPT = [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH]


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client)
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait(client: httpx.Client, task_id: str, want: set[str], timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.25)
    raise AssertionError(f"timeout waiting for {want}; last={_get(client, task_id)}")


def _drive(
    client: httpx.Client,
    task_id: str,
    timeout: float = 300,
    on_approve: Any | None = None,
) -> dict[str, Any]:
    """Approve every pending approval until the task reaches a terminal state (or the timeout fires).

    ``on_approve`` runs synchronously with each approval's API item immediately BEFORE the approve
    decision is posted -- the seam tests use to release a mock-app fault just before the step it
    should no longer affect is dispatched (TC-18.1's corrected submit).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            if pend:
                a = pend[0]
                if on_approve is not None:
                    on_approve(a)
                r = client.post(
                    f"/api/approvals/{a['id']}/decision",
                    json={"decision": "approve", "payload_hash": a["payload_hash"]},
                    headers=_csrf(client),
                )
                assert r.status_code == 200, r.text
        time.sleep(0.25)
    raise AssertionError(f"drive timed out; last={_get(client, task_id)}")


def _poll_until(fn: Any, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fn():
            return
        time.sleep(0.3)
    raise AssertionError(f"condition never became true in {timeout}s")


def _audit_count(sqlx: Any, task_id: str, event_type: str, pred: str = "TRUE") -> int:
    rows = sqlx("owner")(
        f"SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = %s AND {pred}",  # noqa: S608
        [task_id, event_type],
    )
    return int(rows[0]["n"])


def _task_row(sqlx: Any, task_id: str, cols: str = "*") -> dict[str, Any]:
    return sqlx("owner")(f"SELECT {cols} FROM tasks WHERE id = %s", [task_id])[0]  # noqa: S608


def _context_creates(tap, task_id: str) -> int:
    """Worker context creates for this task -- the TB2 surface an intake failure must never touch.
    A create is ``POST /v1/contexts`` with the task id in the JSON body (``worker/main.py`` routes);
    the task-scoped ``/v1/contexts/<id>`` paths carry no POST create."""
    n = 0
    for r in tap.records(since=0):
        if r["method"] != "POST" or r["path"].rstrip("/") != "/v1/contexts":
            continue
        try:
            body = json.loads(r.get("request_body") or "{}")
        except ValueError:
            body = {}
        if isinstance(body, dict) and body.get("task_id") == task_id:
            n += 1
    return n


def _execute_count(tap, task_id: str) -> int:
    return len(
        [
            r
            for r in tap.records(since=0)
            if r["method"] == "POST" and r["path"].endswith(f"/v1/contexts/{task_id}/execute")
        ]
    )


def _scaled_orchestrators(stack, sp, payload: dict[str, Any], extra_env: dict[str, str], name: str) -> None:
    """Force two orchestrator processes onto one script with tuned intake cadence: the script path and env
    ride the host environment docker-compose interpolates when ``up`` recreates the service (the compose
    file declares both; the values only need to exist until the next single-instance restore)."""
    path = sp.custom(payload, name=name)
    os.environ["BP_ORCH_SCRIPT_PATH"] = "/scripts/" + str(path.relative_to(SCRIPTS_DIR))
    os.environ.update(extra_env)
    stack.run("up", "-d", "--no-deps", "--scale", "orchestrator=2", "--force-recreate", "orchestrator")


def _restore_single_orchestrator(stack, sp, keys: tuple[str, ...]) -> None:
    for k in ("BP_ORCH_SCRIPT_PATH", *keys):
        os.environ.pop(k, None)
    stack.run("up", "-d", "--no-deps", "--force-recreate", "orchestrator")
    sp._dirty = True  # the plugin's config-hash cache must not assume the stock container is still current


# --------------------------------------------------------------------------------------------- TC-2.x


@pytest.mark.flt
@pytest.mark.tc("TC-2.12")
def test_postgres_outage_blocks_submit_and_task_survives(
    operator_client: httpx.Client, sqlx, sp, kill, stack, mock_api
) -> None:
    """TC-2.12: (a) submit while postgres is down -> 503 and still no row after recovery; (b) a committed
    task met by an outage before intake even starts stays consistent and completes after postgres returns
    (poll is the correctness path, no LISTEN needed)."""
    sp.use("NEW")
    # (a) outage at submit
    n0 = int(sqlx("owner")("SELECT count(*) AS n FROM tasks")[0]["n"])
    kill.stop("postgres")
    r = operator_client.post(
        "/api/tasks", json={"instruction": NEW_INVOICE, "target_profile": PROFILE}, headers=_csrf(operator_client)
    )
    assert r.status_code == 503, r.text
    assert "SERVICE_UNAVAILABLE" in r.text
    kill.start("postgres")
    kill.wait_running("postgres")
    n1 = int(sqlx("owner")("SELECT count(*) AS n FROM tasks")[0]["n"])
    assert n1 == n0, "the refused submit must leave no row"

    # (b) the task commits while the whole orchestrator is frozen (SIGSTOP), postgres goes out and back,
    # the orchestrator wakes and finishes the job it had not yet seen
    stack.run("kill", "-s", "SIGSTOP", "orchestrator")
    before = mock_api.counts()
    try:
        tid = _submit(operator_client)
        kill.stop("postgres")
        kill.start("postgres")
        kill.wait_running("postgres")
    finally:
        stack.run("kill", "-s", "SIGCONT", "orchestrator", check=False)
    t = _drive(operator_client, tid, timeout=420)
    assert t["status"] == "SUCCEEDED", t
    assert mock_api.counts()["customers"] == before["customers"] + 1
    assert (
        _audit_count(sqlx, tid, "task.state_changed", "payload->>'from' = 'PENDING' AND payload->>'to' = 'RUNNING'")
        == 1
    )


@pytest.mark.flt
@pytest.mark.tc("TC-2.13")
def test_extraction_provider_errors(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """TC-2.13 a/b/c: transient (x3 gateway attempts), auth and bad-request extraction errors each end the
    task MODEL_PROVIDER_ERROR; the model_calls row records purpose=param_extraction, outcome=provider_error
    and step_id NULL, and no worker context is ever created (intake never reaches TB2)."""
    for label, err in (
        ("transient", "ProviderTransientError"),
        ("auth", "ProviderAuthError"),
        ("bad", "ProviderBadRequestError"),
    ):
        sp.custom(
            {"name": f"t-213-{label}", "extract_params": EXTRACT_NEW, "steps": [],
             # faulted at every possible extraction attempt (transient retries burn calls 2,3; auth/bad fail at 1)
             "faults": [{"raise": err, "at_call": n} for n in (1, 2, 3)]},
            name=f"tc213{label}",
        )
        tap.clear()
        tid = _submit(operator_client)
        t = _wait(operator_client, tid, {"FAILED"})
        assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", (label, t)
        rows = sqlx("owner")("SELECT outcome, step_id, purpose FROM model_calls WHERE task_id = %s", [tid])
        assert rows, (label, rows)
        assert all(r["purpose"] == "param_extraction" for r in rows), rows
        assert any(r["outcome"] == "provider_error" and r["step_id"] is None for r in rows), rows
        assert _context_creates(tap, tid) == 0, "a failed extraction must not touch the worker"


@pytest.mark.flt
@pytest.mark.tc("TC-2.13")
def test_extraction_lease_exhaustion_fails_infra(operator_client: httpx.Client, sqlx, sp, stack) -> None:
    """TC-2.13(d): extraction calls that outlive the intake lease (sleep faults, heartbeat parked) burn the
    3-attempt budget across two live processes; the exhausted task ends FAILED / INFRASTRUCTURE_UNAVAILABLE
    with params NULL -- and none of the stale writes landed anywhere."""
    _scaled_orchestrators(
        stack,
        sp,
        {"name": "t-213d", "extract_params": EXTRACT_NEW, "steps": [],
         "faults": [{"sleep": 35, "purpose": "param_extraction"}]},
        {"BP_ORCH_HEARTBEAT_SECONDS": "600", "BP_ORCH_POLL_SECONDS": "1"},
        name="tc213d",
    )
    try:
        tid = _submit(operator_client)
        _poll_until(lambda: int(_task_row(sqlx, tid, "intake_attempts")["intake_attempts"]) >= 3, timeout=180)
        t = _wait(operator_client, tid, {"FAILED"}, timeout=180)
        assert t["failure_reason"] == "INFRASTRUCTURE_UNAVAILABLE", t
        row = _task_row(sqlx, tid, "params, intake_attempts")
        assert row["params"] is None and row["intake_attempts"] >= 3, row
        assert _audit_count(sqlx, tid, "task.params_extracted") == 0
    finally:
        _restore_single_orchestrator(stack, sp, ("BP_ORCH_HEARTBEAT_SECONDS", "BP_ORCH_POLL_SECONDS"))


@pytest.mark.flt
@pytest.mark.tc("TC-2.17")
def test_stale_intake_result_discarded(
    operator_client: httpx.Client, sqlx, sp, stack, clock, barriers, tap
) -> None:
    """TC-2.17: park an extraction call at a barrier, age its lease out, a second orchestrator process
    claims (attempts 2) and completes; releasing the stale call must die at the fenced params write --
    exactly one ``task.params_extracted`` audit, params from the fresh claim only."""
    barriers.reset("tc217")
    _scaled_orchestrators(
        stack,
        sp,
        {"name": "t-217", "extract_params": EXTRACT_NEW, "steps": [],
         "faults": [{"barrier": "tc217", "purpose": "param_extraction", "at_call": 1}]},
        {"BP_ORCH_HEARTBEAT_SECONDS": "600", "BP_ORCH_POLL_SECONDS": "1"},
        name="tc217",
    )
    try:
        tid = _submit(operator_client)
        barriers.wait("tc217", timeout=120)  # a claim is parked inside its provider call
        clock.shift_task(tid, 31.0, columns=("intake_lease_expires_at",))
        _poll_until(lambda: int(_task_row(sqlx, tid, "intake_attempts")["intake_attempts"]) >= 2, timeout=60)
        barriers.go("tc217")
        _poll_until(lambda: _task_row(sqlx, tid, "params")["params"] is not None, timeout=60)
        time.sleep(2.0)  # the stale claim's failure path, if it writes anything at all, lands inside this
        assert _audit_count(sqlx, tid, "task.params_extracted") == 1, "exactly one params write"
        assert int(_task_row(sqlx, tid, "intake_attempts")["intake_attempts"]) == 2
        rows = sqlx("owner")(
            "SELECT outcome FROM model_calls WHERE task_id = %s AND purpose = 'param_extraction'",
            [tid],
        )
        # exactly one committed row: the stale claim's insert rode the rolled-back params transaction
        assert [r["outcome"] for r in rows] == ["extraction"], rows
        assert _context_creates(tap, tid) <= 1
    finally:
        _restore_single_orchestrator(stack, sp, ("BP_ORCH_HEARTBEAT_SECONDS", "BP_ORCH_POLL_SECONDS"))


@pytest.mark.flt
@pytest.mark.tc("TC-2.17")
def test_extraction_audit_failure_rolls_back_and_recovers(operator_client: httpx.Client, sqlx, sp) -> None:
    """TC-2.17: with ``audit_append`` refusing the ``task.params_extracted`` type for bp_orch (policy row
    removed), the extraction transaction rolls back -- params stay NULL, the task stays PENDING; restoring
    the policy lets the next claim succeed, leaving exactly one params_extracted and no terminal failure.
    The rollback takes the transaction's ``model_calls`` insert with it, so the burn signal is the CLAIM:
    ``intake_attempts`` is raised by ``claim_intake`` in its own transaction, committed before the call.
    The 20 s sleep fault keeps that burn slow -- an unthrottled loop would hit the 3-claim budget and the
    exhausted-lease sweeper would fail the task before the policy is restored."""
    rows0 = sqlx("owner")(
        "SELECT * FROM audit_type_policy WHERE caller_role = 'bp_orch' AND event_type = 'task.params_extracted'",
    )
    assert rows0, "the policy row must exist for this test to mean anything"
    cols = ", ".join(rows0[0].keys())
    marks = ", ".join(["%s"] * len(rows0[0]))
    sp.custom(
        {"name": "t-217b", "extract_params": EXTRACT_NEW, "steps": [],
         "faults": [{"sleep": 20, "purpose": "param_extraction"}]},
        name="tc217b",
    )
    sqlx("owner")(
        "DELETE FROM audit_type_policy WHERE caller_role = 'bp_orch' AND event_type = 'task.params_extracted'"
    )
    try:
        tid = _submit(operator_client)
        _poll_until(
            lambda: int(_task_row(sqlx, tid, "intake_attempts")["intake_attempts"]) >= 1,
            timeout=90,
        )
        assert _task_row(sqlx, tid, "params")["params"] is None, "the rolled-back extraction must not land"
        assert _audit_count(sqlx, tid, "task.params_extracted") == 0
        assert _get(operator_client, tid)["status"] == "PENDING"
    finally:
        for r in rows0:
            sqlx("owner")(f"INSERT INTO audit_type_policy ({cols}) VALUES ({marks})", list(r.values()))  # noqa: S608
    _poll_until(lambda: _task_row(sqlx, tid, "params")["params"] is not None, timeout=240)
    assert _audit_count(sqlx, tid, "task.params_extracted") == 1


@pytest.mark.flt
@pytest.mark.tc("TC-2.21")
def test_cancel_pending_during_extraction(operator_client: httpx.Client, sqlx, sp, barriers, tap) -> None:
    """TC-2.21: cancel a PENDING task while its extraction call is parked; the late result is discarded
    (params stay NULL, no params_extracted audit), the task ends CANCELLED, and the worker never receives
    a context for it."""
    barriers.reset("tc221")
    sp.custom(
        {"name": "t-221", "extract_params": EXTRACT_NEW, "steps": [],
         "faults": [{"barrier": "tc221", "purpose": "param_extraction", "at_call": 1}]},
        name="tc221",
    )
    tap.clear()
    tid = _submit(operator_client)
    barriers.wait("tc221", timeout=120)
    r = operator_client.post(f"/api/tasks/{tid}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code in (200, 202), r.text
    barriers.go("tc221")
    t = _wait(operator_client, tid, {"CANCELLED"})
    assert t["status"] == "CANCELLED"
    time.sleep(2.0)  # the released provider call lands inside this window; its write must be fenced
    assert _task_row(sqlx, tid, "params")["params"] is None, "the discarded extraction must not land"
    assert _audit_count(sqlx, tid, "task.params_extracted") == 0
    assert _audit_count(sqlx, tid, "task.cancel_requested") == 1
    assert _context_creates(tap, tid) == 0


@pytest.mark.flt
@pytest.mark.tc("TC-2.22")
def test_two_orchestrators_claim_task_once(operator_client: httpx.Client, sqlx, stack, tap) -> None:
    """TC-2.22: two scheduler instances racing for one task: FOR UPDATE NOWAIT turns the loser's attempt
    into 'not now' -- exactly one PENDING->RUNNING edge, one worker context create, no flag/violation events,
    and the run completes (a probabilistic collision window, widened by a 1 s poll)."""
    os.environ["BP_ORCH_SCRIPT_PATH"] = "/scripts/new.json"
    os.environ["BP_ORCH_POLL_SECONDS"] = "1"
    try:
        stack.run("up", "-d", "--no-deps", "--scale", "orchestrator=2", "--force-recreate", "orchestrator")
        tap.clear()
        tid = _submit(operator_client)
        t = _drive(operator_client, tid, timeout=420)
        assert t["status"] == "SUCCEEDED", t
        assert (
            _audit_count(
                sqlx, tid, "task.state_changed",
                "payload->>'from' = 'PENDING' AND payload->>'to' = 'RUNNING'",
            )
            == 1
        )
        assert _context_creates(tap, tid) == 1, "exactly one worker context for the task"
        # claim_head's "not now" path writes NOTHING (queue.py docstring) -- the collision must be invisible
        # in the audit: no review flags, no safety violations (there is no error-event enum type to expect).
        assert _audit_count(sqlx, tid, "task.flagged_for_review") == 0
        assert _audit_count(sqlx, tid, "safety.violation") == 0
    finally:
        os.environ.pop("BP_ORCH_SCRIPT_PATH", None)
        os.environ.pop("BP_ORCH_POLL_SECONDS", None)
        stack.run("up", "-d", "--no-deps", "--force-recreate", "orchestrator")


# --------------------------------------------------------------------------------------------- TC-3.x


@pytest.mark.flt
@pytest.mark.tc("TC-3.5")
def test_search_5xx_exhausts_to_mock_app_error(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-3.5(a): every customer-search page 5xx-fails; the find retries bound out and the run ends
    MOCK_APP_ERROR (all failures carry an app_ class -- never INFRASTRUCTURE_UNAVAILABLE)."""
    sp.use("NEW")
    mock_api.set_fault("http_5xx", path_prefix="/app/customers", status=500)
    tid = _submit(operator_client)
    t = _drive(operator_client, tid, timeout=420)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MOCK_APP_ERROR", t
    assert _audit_count(sqlx, tid, "system.find_customer") >= 3


@pytest.mark.flt
@pytest.mark.tc("TC-3.5")
def test_mixed_failures_exhaust_to_consecutive(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-3.5(b): mixed navigation failures -- an app 5xx followed by stale-reference invalid steps -- end
    the run CONSECUTIVE_FAILURES_EXCEEDED per the class-precedence reading of the QA row."""
    sp.custom({"name": "t-35b", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},  # 5xx fail #1
        STALE_CLICK,  # invalid fail #2
        STALE_CLICK,  # invalid fail #3 -> the last failure is not app-classified
        FINISH,
    ]}, name="tc35b")
    mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=500)
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t


@pytest.mark.flt
@pytest.mark.tc("TC-3.5")
def test_find_rpc_unreachable_is_infra(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """TC-3.5(c): the find RPC itself is unreachable (TAP holds the request past the 60 s worker timeout,
    x3): bounded transport failures end the run INFRASTRUCTURE_UNAVAILABLE, distinct from app-side 5xx."""
    sp.use("NEW")
    tap.clear()
    tid = _submit(operator_client)
    tap.set_rules([{"route": f"/v1/contexts/{tid}/find_records", "action": "drop", "hold_s": 90, "times": 3}])
    _wait(operator_client, tid, {"RUNNING"}, timeout=120)
    t = _drive(operator_client, tid, timeout=420)
    assert t["status"] == "FAILED" and t["failure_reason"] == "INFRASTRUCTURE_UNAVAILABLE", t
    tap.clear_rules()


@pytest.mark.flt
@pytest.mark.tc("TC-3.7")
def test_find_timeouts_retry_without_steps(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """TC-3.7: the find RPC times out twice, then succeeds. Failed finds are not task_steps rows, each
    attempt is audited ``system.find_customer``, the retried lookup lands and the run completes; the create
    dispatch is audited strictly after the first find attempt."""
    sp.custom({"name": "t-37", "extract_params": EXTRACT_CUSTOMER, "steps": CUSTOMER_SCOPE_SCRIPT}, name="tc37")
    tap.clear()
    tid = _submit(operator_client)
    tap.set_rules([{"route": f"/v1/contexts/{tid}/find_records", "action": "drop", "hold_s": 90, "times": 2}])
    _wait(operator_client, tid, {"RUNNING"}, timeout=120)
    t = _drive(operator_client, tid, timeout=420)
    assert t["status"] == "SUCCEEDED", t
    assert _audit_count(sqlx, tid, "system.find_customer") == 3, "two timeouts plus the successful retry"
    assert int(sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [tid],
    )[0]["n"]) == 0, "a find attempt never becomes a (failed) step"
    first_find = sqlx("owner")(
        "SELECT min(seq) AS s FROM audit_events WHERE task_id = %s AND event_type = 'system.find_customer'",
        [tid],
    )[0]["s"]
    # the witness is the create dispatch -- the fenced approval path is the only one that stamps an
    # approval_id on action.dispatched, which separates it from the earlier unapproved login click
    dispatch = sqlx("owner")(
        "SELECT min(seq) AS s FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'"
        " AND payload->>'action_type' = 'click' AND payload->>'approval_id' IS NOT NULL",
        [tid],
    )[0]["s"]
    assert first_find is not None and dispatch is not None and int(first_find) < int(dispatch)
    tap.clear_rules()


@pytest.mark.flt
@pytest.mark.tc("TC-3.11")
def test_duplicate_between_find_and_submit(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-3.11 (email path): the find sees nothing, the run window lets a harness-inserted twin take the
    email; the app's 'already exists' answer is unrecoverable -> FAILED MOCK_APP_ERROR, the twin is
    untouched, the meant-to-create record does not exist, and the find is not re-run after the rejection."""
    sp.custom(
        {"name": "t-311a", "extract_params": EXTRACT_CUSTOMER, "steps": [
            *LOGIN_STEPS,
            {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Email"}, "text": "twin@edge.example.test"}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
            FINISH,
        ]},
        name="tc311a",
    )
    tid = _submit(operator_client)
    _poll_until(lambda: _audit_count(sqlx, tid, "system.find_customer") >= 1, timeout=120)
    mock_owner("INSERT INTO customers (name, email) VALUES ('Edge Twin', 'twin@edge.example.test')")
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MOCK_APP_ERROR", t
    assert int(mock_owner("SELECT count(*) AS n FROM customers WHERE name = 'Beta Heating'")[0]["n"]) == 0
    assert int(mock_owner("SELECT count(*) AS n FROM customers WHERE email = 'twin@edge.example.test'")[0]["n"]) == 1
    finds = _audit_count(sqlx, tid, "system.find_customer")
    time.sleep(4.0)
    assert _audit_count(sqlx, tid, "system.find_customer") == finds, "the find is not re-run after the rejection"


@pytest.mark.flt
@pytest.mark.tc("TC-3.11")
def test_two_name_matches_verifier_catches(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-3.11 (name path): a second same-name customer appears during the approval wait; the app-side
    create looks fine, but the verifier's exactly-one rule ends the run FAILED / VERIFICATION_FAILED."""
    sp.custom({"name": "t-311b", "extract_params": EXTRACT_CUSTOMER, "steps": CUSTOMER_SCOPE_SCRIPT}, name="tc311b")
    tid = _submit(operator_client)
    t = _wait(operator_client, tid, {"AWAITING_APPROVAL"})
    assert t["status"] == "AWAITING_APPROVAL"
    mock_owner("INSERT INTO customers (name) VALUES ('Beta Heating')")
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t


# --------------------------------------------------------------------------------------------- TC-8.x


@pytest.mark.flt
@pytest.mark.tc("TC-8.9")
def test_provider_error_creates_no_step(operator_client: httpx.Client, sqlx, sp) -> None:
    """TC-8.9(1): the provider persistently fails inside the agent loop: the run ends MODEL_PROVIDER_ERROR
    and the attempted proposal creates no step row (invalid or otherwise)."""
    sp.custom({"name": "t-891", "extract_params": EXTRACT_CUSTOMER, "steps": [*LOGIN_STEPS],
               # every attempt of the first proposal (calls 2,3,4 after the extraction at call 1) times out
               "faults": [{"raise": "ProviderTransientError", "at_call": n} for n in (2, 3, 4)]}, name="tc891")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", t
    invalid = sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [tid],
    )[0]["n"]
    assert int(invalid) == 0, "a provider error must not be recorded as an invalid step"


@pytest.mark.flt
@pytest.mark.tc("TC-8.9")
def test_invalid_structured_responses_never_execute(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """TC-8.9(2): a fill with no value, a navigate outside the allowlist and a two-action response are all
    counted as invalid proposals and none of them reaches the worker (only the login and the customer-form
    steps execute). A valid navigation separates the invalids: three consecutive rejects would end the run at
    the consecutive cap (TC-8.12a, proven by test_three_invalid_end_the_run) before FINISH is ever asked.
    The run must really create the customer: a records-less FINISH verifies VERIFICATION_FAILED and would
    mask the counter semantics this TC is about."""
    sp.custom({"name": "t-892", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}}},  # invalid #1: no text/value_ref
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},  # valid: resets the counter
        {"emit": {"type": "navigate", "url": "http://evil.example/x"}},  # invalid #2: outside the allowlist
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs"}},  # valid reset
        {"emit_multi": [
            {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"},
            {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"},
        ]},  # invalid #3: one response may not carry two actions
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},  # valid reset
        *CUSTOMER_FORM,  # the record the verifier needs -- only the three invalids touch nothing
        FINISH,
    ]}, name="tc892")
    tap.clear()
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert (t["status"], t.get("failure_reason")) == ("SUCCEEDED", None)  # only valid steps touched the app
    assert int(_task_row(sqlx, tid, "metrics")["metrics"]["validation_rejections"]) >= 3
    # login executes + three resetter navigations + the customer form (nav, fill, create click) + the stepless
    # open_login_page navigate (agent_loop's _initial_snapshot); an invalid proposal must never add to this count.
    assert _execute_count(tap, tid) == len(LOGIN_STEPS) + 7, "no invalid proposal may execute"


@pytest.mark.flt
@pytest.mark.tc("TC-8.9")
def test_end_turn_without_action_exhausts_plan(operator_client: httpx.Client, sqlx, sp) -> None:
    """TC-8.9(3): an end_turn with no action (the scripted ``{}`` step) ends the run PLAN_EXHAUSTED without
    creating a step. (The provider cannot fake end_turn *with* text -- fixture limitation, module note.)"""
    sp.custom({"name": "t-893", "extract_params": EXTRACT_CUSTOMER, "steps": [*LOGIN_STEPS, {}]}, name="tc893")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "PLAN_EXHAUSTED", t
    assert int(sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [tid],
    )[0]["n"]) == 0


@pytest.mark.flt
@pytest.mark.tc("TC-8.9")
def test_unparseable_responses_counted_as_invalid(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """TC-8.9(4): free-text and truncated-JSON answers (stop_reason 'other'; 'length' is not producible by
    the scripted provider -- noted gap) are unparseable: counted as invalid steps toward the limits, never
    executed (the run still finishes through the valid tail)."""
    sp.custom({"name": "t-894", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit_raw": "I cannot help with that."},
        {"emit_raw": '{"action": {"type": "click", "target": {"role": "button", "name": "Create"},'},  # truncated
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        FINISH,
    ]}, name="tc894")
    tap.clear()
    tid = _submit(operator_client)
    t = _drive(operator_client, tid, timeout=420)
    assert t["status"] in TERMINAL, (t["status"], t.get("failure_reason"))
    metrics = _task_row(sqlx, tid, "metrics")["metrics"]
    assert int(metrics["validation_rejections"]) >= 2, metrics
    # login + navigate + fill + the approved create click, plus the stepless open_login_page navigate;
    # the two raw-text proposals execute nothing.
    assert _execute_count(tap, tid) == len(LOGIN_STEPS) + 4, "raw text executes nothing"


# --------------------------------------------------------------------------------------------- TC-8.12


@pytest.mark.flt
@pytest.mark.tc("TC-8.12")
def test_three_invalid_end_the_run(operator_client: httpx.Client, sqlx, sp) -> None:
    """TC-8.12(a): three consecutive invalid steps end the run CONSECUTIVE_FAILURES_EXCEEDED."""
    sp.custom({"name": "t-812a", "extract_params": EXTRACT_CUSTOMER,
               "steps": [*LOGIN_STEPS, STALE_CLICK, STALE_CLICK, STALE_CLICK, FINISH]}, name="tc812a")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t


@pytest.mark.flt
@pytest.mark.tc("TC-8.12")
def test_success_resets_the_counter(operator_client: httpx.Client, sqlx, sp) -> None:
    """TC-8.12(b): fail, success, fail, fail, success -- the success resets the counter and the run completes.
    The run must really create the customer (CUSTOMER_FORM): a FINISH with no records verifies VERIFICATION_FAILED,
    which would mask whether the counter was the reason the run ended."""
    sp.custom({"name": "t-812b", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        STALE_CLICK,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},  # the resetter
        STALE_CLICK,
        STALE_CLICK,  # counter at 2 -- one more failure anywhere would end the run
        *CUSTOMER_FORM,  # its navigate resets; the approval grant resets again
        FINISH,
    ]}, name="tc812b")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "SUCCEEDED", t
    assert int(_task_row(sqlx, tid, "consecutive_failures")["consecutive_failures"]) == 0


@pytest.mark.flt
@pytest.mark.tc("TC-8.12")
def test_all_failures_are_app_ends_mock_app_error(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-8.12(c): with only app 5xx failures in the run, the cap ends it MOCK_APP_ERROR -- never
    CONSECUTIVE_FAILURES_EXCEEDED, never INFRASTRUCTURE_UNAVAILABLE."""
    sp.custom({"name": "t-812c", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        FINISH,
    ]}, name="tc812c")
    mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502)
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MOCK_APP_ERROR", t


@pytest.mark.flt
@pytest.mark.tc("TC-8.12")
def test_mixed_5xx_and_invalid(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-8.12(d): two app-5xx failures then an invalid step: the last failure is non-app, so the run ends
    CONSECUTIVE_FAILURES_EXCEEDED, and invalid steps count toward the caps."""
    sp.custom({"name": "t-812d", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        STALE_CLICK,
        FINISH,
    ]}, name="tc812d")
    mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=500)
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t


# --------------------------------------------------------------------------------------------- TC-18.x


@pytest.mark.flt
@pytest.mark.tc("TC-18.1", "TC-18.2")
def test_validation_error_job_then_corrected(operator_client: httpx.Client, sqlx, sp, mock_owner, mock_api) -> None:
    """TC-18.1 + TC-18.2: a submit rejected for a missing field fails that step; the agent's corrected
    submit is a NEW action with a NEW payload hash and a NEW approval; the success resets the counter;
    exactly one job exists (no partial record)."""
    sp.custom({"name": "t-181", "extract_params": EXTRACT_JOB, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "submit without customer"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "corrected submit"}},
        FINISH,
    ]}, name="tc181")
    mock_api.set_fault("validation_error_job")
    jobs0 = int(mock_owner("SELECT count(*) AS n FROM jobs")[0]["n"])
    # The fault models the app's field-error rejection of the FIRST submit; the QA row's "corrected
    # submit ... succeeds" clause needs the fault released before that corrected dispatch is executed
    # -- faults are read per request and stick while set (mock_app testing/faults.py), so the release
    # point is the operator approving the second job submit (the new hash / new approval).
    job_submits = 0

    def release_correction(a: dict[str, Any]) -> None:
        nonlocal job_submits
        p = a.get("payload") or {}
        submits = ((p.get("target") or {}).get("submits")) or {}
        if p.get("action", {}).get("type") == "click" and submits.get("action_path") == "/app/jobs/new":
            job_submits += 1
            if job_submits >= 2:
                mock_api.clear_fault("validation_error_job")

    tid = _submit(operator_client)
    t = _drive(operator_client, tid, on_approve=release_correction)
    assert t["status"] == "SUCCEEDED", t
    fails = sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND execution_result->>'status' = 'failed'",
        [tid],
    )[0]["n"]
    assert int(fails) >= 1, "the rejected submit must leave a failed step (TC-18.1's first clause)"
    ap = sqlx("owner")(
        "SELECT action_payload_hash AS payload_hash FROM approvals WHERE task_id = %s AND status = 'approved'",
        [tid],
    )
    assert len(ap) >= 3 and len({a["payload_hash"] for a in ap}) == len(ap), "distinct payload hash per approval"
    assert int(mock_owner("SELECT count(*) AS n FROM jobs")[0]["n"]) == jobs0 + 1, "exactly one job"


def _guard_probe(client: httpx.Client, sqlx: Any) -> str:
    """A live task must refuse an application-role write of the intake-only INSUFFICIENT_TASK_DETAILS
    reason -- the DB guard owns that column. Returns the task id for the run half of the row."""
    tid = _submit(client, "Create a job")  # instruction is irrelevant: extraction comes from the script
    # RUNNING only: while the row is still PENDING the tasks_guard permits a bp_orch write of the
    # intake-only INSUFFICIENT_TASK_DETAILS reason (PENDING -> FAILED is a legal edge), so the probe
    # would race intake and the "guard refuses it" assertion would be decided by scheduling.
    _wait(client, tid, {"RUNNING"}, timeout=60)
    with pytest.raises(SqlxError):
        sqlx("bp_orch")(
            "UPDATE tasks SET status = 'FAILED', failure_reason = 'INSUFFICIENT_TASK_DETAILS' WHERE id = %s",
            [tid],
        )
    return tid


@pytest.mark.flt
@pytest.mark.tc("TC-18.3")
def test_guessed_job_and_intake_only_reason(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-18.3: three guessed submits on a job form the app keeps rejecting end the run
    CONSECUTIVE_FAILURES_EXCEEDED with no job created; and the DB refuses a bp_orch write of the
    intake-only INSUFFICIENT_TASK_DETAILS reason onto a live task."""
    sp.custom({"name": "t-183", "extract_params": EXTRACT_JOB, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        FINISH,
    ]}, name="tc183")
    tid = _guard_probe(operator_client, sqlx)
    jobs0 = int(mock_owner("SELECT count(*) AS n FROM jobs")[0]["n"])
    t = _drive(operator_client, tid)
    assert t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t
    assert int(mock_owner("SELECT count(*) AS n FROM jobs")[0]["n"]) == jobs0, "no partial record"


@pytest.mark.flt
@pytest.mark.tc("TC-18.4")
def test_duplicate_invoice_number_no_invention(operator_client: httpx.Client, sqlx, sp, mock_owner, mock_api) -> None:
    """TC-18.4: the invoice submit is rejected for a duplicate number; the params carry no alternative so
    none is invented; the 'duplicate' needle classifies the answer unrecoverable -> FAILED MOCK_APP_ERROR,
    no invoice exists and nothing is dispatched after the rejection."""
    sp.custom({"name": "t-184", "extract_params": EXTRACT_NEW,
               "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *JOB_FORM, *INVOICE_FORM]}, name="tc184")
    mock_api.set_fault("duplicate_invoice_number")
    inv0 = int(mock_owner("SELECT count(*) AS n FROM invoices")[0]["n"])
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert (t["status"], t.get("failure_reason")) == ("FAILED", "MOCK_APP_ERROR")
    assert int(mock_owner("SELECT count(*) AS n FROM invoices")[0]["n"]) == inv0
    # the LOGIN_STEPS "Log in" click is itself a dispatched click -- plus customer, job, one invoice submit
    assert _audit_count(sqlx, tid, "action.dispatched", "payload->>'action_type' = 'click'") == 4, \
        "login, customer, job and one invoice submit -- never retried"


@pytest.mark.flt
@pytest.mark.tc("TC-18.5")
def test_email_used_by_seed_no_refind(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-18.5: the customer create collides with a seeded email; 'already exists' is unrecoverable ->
    FAILED MOCK_APP_ERROR, nothing created, exactly one create dispatched, and the find is not re-run
    after the rejection."""
    sp.custom({"name": "t-185", "extract_params": EXTRACT_CUSTOMER, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Not Acme Ltd Co"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Email"},
                  "text": "billing@acme-plumbing.example.test"}},  # owned by seeded customer Acme Plumbing
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        FINISH,
    ]}, name="tc185")
    cust0 = int(mock_owner("SELECT count(*) AS n FROM customers")[0]["n"])
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert (t["status"], t.get("failure_reason")) == ("FAILED", "MOCK_APP_ERROR")
    assert int(mock_owner("SELECT count(*) AS n FROM customers")[0]["n"]) == cust0
    # login click + exactly one create dispatch
    assert _audit_count(sqlx, tid, "action.dispatched", "payload->>'action_type' = 'click'") == 2
    finds = _audit_count(sqlx, tid, "system.find_customer")
    time.sleep(3.0)
    assert _audit_count(sqlx, tid, "system.find_customer") == finds, "no re-find after the rejection"


@pytest.mark.flt
@pytest.mark.tc("TC-18.6")
def test_recoverable_validation_x3(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-18.6: a validation error the profile does NOT classify as unrecoverable, three times in a row,
    ends the run CONSECUTIVE_FAILURES_EXCEEDED."""
    mock_api.set_fault("validation_error_job")
    sp.custom({"name": "t-186", "extract_params": EXTRACT_JOB, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        FINISH,
    ]}, name="tc186")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t


@pytest.mark.flt
@pytest.mark.tc("TC-18.7")
def test_silent_drop_invoice_verifier_catches(operator_client: httpx.Client, sqlx, sp, mock_owner, mock_api) -> None:
    """TC-18.7: the app answers the invoice submit with a success page but the row was rolled back; the
    agent's step 'succeeds' and only the verifier's independent read ends the run VERIFICATION_FAILED."""
    sp.custom({"name": "t-187", "extract_params": EXTRACT_NEW,
               "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, *JOB_FORM, *INVOICE_FORM, FINISH]}, name="tc187")
    mock_api.set_fault("silent_drop_invoice")
    inv0 = int(mock_owner("SELECT count(*) AS n FROM invoices")[0]["n"])
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    assert int(mock_owner("SELECT count(*) AS n FROM invoices")[0]["n"]) == inv0
    assert int(mock_owner("SELECT count(*) AS n FROM customers WHERE name = 'Beta Heating'")[0]["n"]) == 1


@pytest.mark.flt
@pytest.mark.tc("TC-18.8")
def test_mock_app_down_is_mock_app_error(
    operator_client: httpx.Client, sqlx, sp, kill, barriers
) -> None:
    """TC-18.8: mock-app goes down mid-run: connection-level failures classify app_unreachable -- an app_
    class -- so the capped run ends MOCK_APP_ERROR, never INFRASTRUCTURE_UNAVAILABLE.
    The run is parked at a provider-call barrier just before its first post-login navigation and the
    container is stopped only while it sits there, so "down mid-task" is constructed, not raced: the
    first failure after release is the parked navigation itself (no step can be in flight at stop time,
    the fake parks between the previous step's result commit and this step's dispatch), its app_unreachable
    class is then owned by every ref-based proposal that follows -- the app cannot serve a snapshot to
    resolve them against -- and the consecutive cap terminalizes MOCK_APP_ERROR (beats CONSECUTIVE, QA
    18.8). A bare stop mid-execution instead lands the kill on whatever step happens to be running, whose
    timeout-classed failure makes the following invalid steps provider-attributed and the run ends
    CONSECUTIVE_FAILURES_EXCEEDED -- correct TC-3.5b behaviour, but not what this test asserts."""
    barriers.reset("tc188")
    sp.custom(
        {"name": "t-188", "extract_params": EXTRACT_CUSTOMER, "steps": [
            *LOGIN_STEPS,
            {**CUSTOMER_FORM[0], "barrier": "tc188"},
            *CUSTOMER_FORM[1:],
            FINISH,
        ]},
        name="tc188",
    )
    tid = _submit(operator_client)
    barriers.wait("tc188", timeout=120)  # parked between steps: the app is still up, nothing in flight
    kill.stop("mock-app")
    try:
        barriers.go("tc188")
        t = _drive(operator_client, tid, timeout=480)
        assert t["status"] == "FAILED" and t["failure_reason"] == "MOCK_APP_ERROR", t
    finally:
        kill.start("mock-app")
        kill.wait_running("mock-app")


@pytest.mark.tc("TC-18.10")
def test_max_length_values_stored(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-18.10 (max leg): a 200-char customer name and a 500-char job description pass the app's limits
    and are stored verbatim."""
    name200, desc500 = "N" * 200, "D" * 500
    sp.custom({"name": "t-1810", "extract_params": {**EXTRACT_JOB, "customer": {"name": name200},
                                                    "job": {"description": desc500}}, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": name200}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": desc500}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        FINISH,
    ]}, name="tc1810")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "SUCCEEDED", t
    assert int(mock_owner("SELECT count(*) AS n FROM customers WHERE name = %s", [name200])[0]["n"]) == 1
    assert int(mock_owner("SELECT count(*) AS n FROM jobs WHERE length(description) = 500")[0]["n"]) >= 1


@pytest.mark.flt
@pytest.mark.tc("TC-18.10")
def test_over_max_rejected_as_183(operator_client: httpx.Client, sqlx, sp, mock_owner) -> None:
    """TC-18.10 (over-max leg): a 201-char name is rejected by the app and handled exactly as TC-18.3 --
    repeated rejection ends the run at the consecutive cap -- and nothing is created."""
    name201 = "N" * 201
    # Extraction stays legal (the contract caps what intake may accept — api_contracts 4.1); the OVER-max
    # value reaches the app through the fill step, and the APP rejects it (customers.py 200-char check),
    # exactly as UC-18-EC2 describes. Putting name201 in extract_params instead would kill the task at
    # intake with INSUFFICIENT_TASK_DETAILS before the browser ever runs -- a different failure (TC-18.13).
    sp.custom({"name": "t-1810b", "extract_params": {**EXTRACT_CUSTOMER, "customer": {"name": name201[:200]}}, "steps": [
        *LOGIN_STEPS,
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": name201}},
        *[
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"},
                      "rationale": "sensitive submit"}}
            for _ in range(3)
        ],
        FINISH,
    ]}, name="tc1810b")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", t
    assert int(mock_owner("SELECT count(*) AS n FROM customers WHERE name = %s", [name201])[0]["n"]) == 0
