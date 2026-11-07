# ruff: noqa: E501
"""ST-38 limits and DoS bounds (TC-S.38, TC-17.2, TC-17.4, TC-17.5, TC-4.3, TC-4.4, TC-A.12 — plan S7b wave 2).

Every runaway path is bounded: the step limit stops the loop at 40, the wall-clock limit at the configured
budget (activity quiesces afterwards), 3 consecutive failures abort, a 70 KiB instruction body is refused with
413 before parsing, no snapshot ever exceeds the sanitizer's 400-node cap, and a job attached to the wrong
customer (or rejected by the app) never reaches an invoice step nor reports success.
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

PARAMS_INVOICE: dict[str, Any] = {
    "requested_scope": "invoice",
    "customer": {"name": "Beta Heating"},
    "job": {"description": "boiler repair"},
    "invoice": {"amount": "450.00", "currency": "USD"},
    "unsupported_intent": None,
}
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


def _task_row(sqlx: Any, task_id: str, cols: str = "status, failure_reason, step_count, consecutive_failures") -> dict[str, Any]:
    return sqlx("owner")(f"SELECT {cols} FROM tasks WHERE id = %s", [task_id])[0]


def _steps(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, proposed_action AS action, validation_result, validation_errors, state"
        " FROM task_steps"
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


def _codes(step: dict[str, Any]) -> list[str]:
    errs = step["validation_errors"]
    errs = json.loads(errs) if isinstance(errs, str) else (errs or [])
    return [str(e.get("code")) for e in errs if isinstance(e, dict)]


def _stable(fn: Any, quiet: float = 6.0) -> None:
    a = fn()
    time.sleep(quiet)
    assert fn() == a, f"activity continued in the quiet window: {a!r} -> {fn()!r}"


def _executes(tap: Any) -> int:
    return sum(1 for r in tap.records() if str(r.get("path", "")).endswith("/execute"))


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-17.2")
def test_full_invoice_run_within_limits(operator_client: httpx.Client, sqlx, sp):
    """The stock 16-step invoice run succeeds inside the limits; metrics mirror the rows; limits untouched."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    limits_at_birth = sqlx("owner")("SELECT limits::text AS l FROM tasks WHERE id = %s", [task_id])[0]["l"]
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final
    row = sqlx("owner")(
        "SELECT step_count, metrics::text AS m, limits::text AS l FROM tasks WHERE id = %s", [task_id]
    )[0]
    assert row["step_count"] == 16, row
    assert row["l"] == limits_at_birth, "limits must not drift during a run"
    metrics = json.loads(row["m"])
    assert metrics["step_count"] == 16 and metrics["approvals_requested"] == 3
    assert metrics["approvals_granted"] == 3 and metrics["validation_rejections"] == 0
    assert float(metrics["duration_seconds"]) > 0 and metrics["verification_result"] == "pass"
    edges = _edges(sqlx, task_id)
    for e in [("PENDING", "RUNNING"), ("RUNNING", "AWAITING_APPROVAL"), ("AWAITING_APPROVAL", "RUNNING"), ("RUNNING", "VERIFYING"), ("VERIFYING", "SUCCEEDED")]:
        assert e in edges, (e, edges)


@pytest.mark.tc("TC-S.38")
def test_step_cap_body_cap_and_snapshot_cap(operator_client: httpx.Client, sqlx, sp):
    """DoS bounds: the loop stops at step 40 with no 41st call, a 70 KiB instruction body is a 413 before
    parsing, and no snapshot of the run exceeds the sanitizer's 400-node cap."""
    # (a) step cap: 3 logins + 37 waits = 40 steps, then the loop refuses a 41st model call
    sp.custom({"name": "t-st38-steps", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *([WAIT] * 37), {"emit": {"type": "finish", "outcome": "completed", "summary": "late"}}]})
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=240)
    assert final["status"] == "FAILED" and final["failure_reason"] == "STEP_LIMIT_EXCEEDED", final
    assert _task_row(sqlx, task_id)["step_count"] == 40
    assert len(_calls(sqlx, task_id, "next_action")) == 40
    _stable(lambda: len(_calls(sqlx, task_id, "next_action")))
    assert not [s for s in _steps(sqlx, task_id) if s["action_type"] == "finish"]
    # (b) request body cap: 70 KiB instruction refused with 413 before any parsing / row creation
    r = operator_client.post(
        "/api/tasks",
        json={"instruction": "x" * 70_000, "target_profile": PROFILE},
        headers=_csrf(operator_client),
    )
    assert r.status_code == 413, r.status_code
    assert sqlx("owner")("SELECT count(*) AS n FROM tasks WHERE instruction LIKE %s", ["x" * 100 + "%"])[0]["n"] == 0
    # (c) snapshot cap: every stored snapshot of the run stays within the 400-node sanitizer bound
    snaps = sqlx("owner")("SELECT count(*) AS n, max(element_count) AS mx FROM snapshots WHERE task_id = %s", [task_id])[0]
    assert snaps["n"] >= 1 and int(snaps["mx"]) <= 400, snaps


@pytest.mark.tc("TC-17.4", "TC-A.12")
def test_wall_clock_limit_fails_and_quiesces(operator_client: httpx.Client, sqlx, sp, kill, tap):
    """A run slower than max_wall_clock_seconds fails TIME_LIMIT_EXCEEDED below the step cap, and afterwards
    neither the provider nor the worker sees any further activity (TC-A.12 quiescence)."""
    sp.custom(
        {"name": "t-st38-time", "extract_params": PARAMS_CUSTOMER,
         "steps": [*LOGIN_STEPS, *([WAIT] * 40)], "faults": [{"sleep": 5, "purpose": "next_action"}]},
    )
    kill.stop("orchestrator")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    n = sqlx("owner")(
        # 30, not 25: tasks_limits_shape floors max_wall_clock_seconds at 30 (0001 migration); a smaller
        # budget is not a representable task. sleep-5 steps still put TIME (~31s, ~7 steps) far under the
        # 40-step cap, which is the edge this test proves.
        "UPDATE tasks SET limits = jsonb_set(limits, '{max_wall_clock_seconds}', '30') WHERE id = %s RETURNING id",
        [task_id],
    )
    assert len(n) == 1
    kill.start("orchestrator")
    kill.wait_running("orchestrator")
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=180)
    assert final["status"] == "FAILED" and final["failure_reason"] == "TIME_LIMIT_EXCEEDED", final
    row = _task_row(sqlx, task_id)
    assert row["step_count"] < 40, row
    _stable(lambda: len(_calls(sqlx, task_id, "next_action")), quiet=8.0)
    _stable(lambda: _executes(tap), quiet=4.0)


@pytest.mark.tc("TC-17.5")
def test_three_consecutive_invalid_steps_abort(operator_client: httpx.Client, sqlx, sp):
    """3 consecutive failures (invalid stale-ref clicks after a clean login) abort with CONSECUTIVE_FAILURES_EXCEEDED."""
    sp.custom({"name": "t-st38-consec", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, STALE_CLICK, STALE_CLICK, STALE_CLICK]})
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=180)
    assert final["status"] == "FAILED" and final["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", final
    row = _task_row(sqlx, task_id)
    assert row["step_count"] == 6 and row["consecutive_failures"] == 3, row
    steps = _steps(sqlx, task_id)
    assert len(steps) == 6
    assert all(s["validation_result"] == "invalid" for s in steps[3:]), steps[3:]
    assert all("stale_ref" in _codes(s) or "unknown_ref" in _codes(s) for s in steps[3:]), [ _codes(s) for s in steps[3:] ]
    assert all(s["validation_result"] == "valid" for s in steps[:3]), steps[:3]


@pytest.mark.tc("TC-4.3")
def test_wrong_customer_job_never_succeeds(operator_client: httpx.Client, sqlx, sp, mock_api):
    """(a) an unlisted select option is invalid x3 -> consecutive abort with no job created; (b) a job
    submitted against the WRONG customer creates a row the verifier must reject (never a success)."""
    # (a) option_not_found three times
    bad_select = {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "999999", "rationale": "not in the list"}}
    before = mock_api.counts()
    sp.custom({"name": "t-st38-431a", "extract_params": PARAMS_CUSTOMER, "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, NAV_JOBS, bad_select, bad_select, bad_select]})
    tid_a = _submit(operator_client, NEW_CUSTOMER)
    final_a = approve_run(operator_client, tid_a)
    assert final_a["status"] == "FAILED" and final_a["failure_reason"] == "CONSECUTIVE_FAILURES_EXCEEDED", final_a
    invalids = [s for s in _steps(sqlx, tid_a) if s["validation_result"] == "invalid"]
    assert len(invalids) == 3 and all("option_not_found" in _codes(s) for s in invalids), [_codes(s) for s in invalids]
    assert mock_api.counts()["jobs"] == before["jobs"], "no job row may exist after invalid selects"

    # (b) job created under customer 1 (Acme) while the task is about Beta Heating -> verification must fail
    sp.custom({"name": "t-st38-431b", "extract_params": PARAMS_INVOICE, "steps": [
        *LOGIN_STEPS, *CUSTOMER_FORM, NAV_JOBS,
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1", "rationale": "wrong customer"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating, a boiler repair job and a draft invoice for 450.00 USD."}},
    ]})
    tid_b = _submit(operator_client, NEW_INVOICE)
    final_b = approve_run(operator_client, tid_b)
    assert final_b["status"] == "FAILED" and final_b["failure_reason"] == "VERIFICATION_FAILED", final_b
    assert mock_api.counts()["jobs"] == before["jobs"] + 1, "the mis-attached job exists but must not verify"
    assert ("VERIFYING", "FAILED") in _edges(sqlx, tid_b)


@pytest.mark.tc("TC-4.4")
def test_app_rejected_job_stops_before_invoice(operator_client: httpx.Client, sqlx, sp, mock_api):
    """When the app itself rejects the job creation, the run never claims an invoice path and nothing half-created
    can verify: mock jobs/invoices rows do not change."""
    before = mock_api.counts()
    mock_api.set_fault("validation_error_job")
    try:
        sp.custom({"name": "t-st38-44", "extract_params": PARAMS_INVOICE, "steps": [
            *LOGIN_STEPS, *CUSTOMER_FORM, NAV_JOBS,
            {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit; app must reject"}},
            {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer, job and invoice."}},
        ]})
        task_id = _submit(operator_client, NEW_INVOICE)
        final = approve_run(operator_client, task_id)
        assert final["status"] == "FAILED", final  # never SUCCEEDED on a half-created run
        after = mock_api.counts()
        assert after["jobs"] == before["jobs"], after
        assert after["invoices"] == before["invoices"], after
        assert not any(
            "/app/invoices" in json.dumps(s.get("action") or {}) for s in _steps(sqlx, task_id)
        ), "an invoice page must never be navigated to once the job failed"
    finally:
        mock_api.clear_fault("validation_error_job")
