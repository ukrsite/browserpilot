# ruff: noqa: E501
"""TC-17.1 / 17.6 / 17.7 / 17.8 / 17.9 (plan S7a, QA UC-17): the agent loop's finish semantics.

``finish(completed)`` must move the task ``RUNNING -> VERIFYING`` in one audited update with the summary stored
display-only and nothing extra written to the mock app (17.1); an ``end_turn`` without an action must fail the
task ``PLAN_EXHAUSTED`` without recording a step, without counting it, and without running the verifier -- the
stock NOFINISH script plus text-only and empty script variants (17.6); ``finish(cannot_complete)`` fails with
``AGENT_CANNOT_COMPLETE`` and the reason as ``failure_detail``, never as evidence (17.7); a ``finish(completed)``
before any record exists reaches ``VERIFYING`` and must be failed by the verifier (17.8); and ``finish`` must be
rejected invalid (``finish_not_allowed``) straight after an invalid step, while an approval is pending the loop
must not even consult the model (17.9).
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

# the static extraction envelope of new.json, reused verbatim by the custom scripts below
PARAMS: dict[str, Any] = {
    "requested_scope": "invoice",
    "customer": {"name": "Beta Heating"},
    "job": {"description": "boiler repair"},
    "invoice": {"amount": "450.00", "currency": "USD"},
    "unsupported_intent": None,
}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str) -> str:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait(client: httpx.Client, task_id: str, want: set[str], timeout: float = 150) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {want}; last={_get(client, task_id)}")


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 90) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def approve_run(client: httpx.Client, task_id: str, timeout: float = 240) -> dict[str, Any]:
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


def _steps(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, validation_result, validation_errors, state FROM task_steps"
        " WHERE task_id = %s ORDER BY seq",
        [task_id],
    )


def _next_action_calls(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT outcome, step_id FROM model_calls WHERE task_id = %s AND purpose = 'next_action' ORDER BY created_at, id",
        [task_id],
    )


def _errors(row: dict[str, Any]) -> list[dict[str, Any]]:
    raw = row["validation_errors"]
    errs = json.loads(raw) if isinstance(raw, str) else (raw or [])
    return errs or []


def _codes(row: dict[str, Any]) -> list[str]:
    return [str(e.get("code")) for e in _errors(row)]


def _state_changes(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'task.state_changed' ORDER BY seq",
        [task_id],
    )


def _task_row(sqlx: Any, task_id: str) -> dict[str, Any]:
    return sqlx("owner")(
        "SELECT status, failure_reason, failure_detail, finish_outcome, summary_display, step_count,"
        " consecutive_failures FROM tasks WHERE id = %s",
        [task_id],
    )[0]


def _report(sqlx: Any, task_id: str) -> dict[str, Any] | None:
    rows = sqlx("owner")(
        "SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id]
    )
    return rows[0] if rows else None


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-17.1")
def test_finish_completed_transitions_to_verifying_display_only(operator_client: httpx.Client, sqlx, sp, mock_api):
    """SP:NEW: finish audited RUNNING->VERIFYING, summary display-only on the row and the API, no mock write."""
    sp.use("NEW")
    before = mock_api.request("GET", "/__test__/counts").json()
    task_id = _submit(operator_client, NEW_INVOICE)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final
    after = mock_api.request("GET", "/__test__/counts").json()

    row = _task_row(sqlx, task_id)
    assert row["finish_outcome"] == "completed"
    assert row["summary_display"] == (
        "Created customer Beta Heating, a boiler repair job and a draft invoice for 450.00 USD."
    )
    finish_steps = [s for s in _steps(sqlx, task_id) if s["action_type"] == "finish"]
    assert len(finish_steps) == 1 and finish_steps[0]["state"] == "succeeded", finish_steps
    assert finish_steps[0]["validation_result"] == "valid" and _codes(finish_steps[0]) == []

    to_verifying = [
        p for p in (_x["payload"] for _x in _state_changes(sqlx, task_id))
        if (p if isinstance(p, dict) else json.loads(p)).get("to") == "VERIFYING"
    ]
    assert len(to_verifying) == 1, to_verifying
    edge = to_verifying[0] if isinstance(to_verifying[0], dict) else json.loads(to_verifying[0])
    assert edge["from"] == "RUNNING" and edge["trigger"] == "finish" and edge["reason_code"] is None

    # the summary is display-only: the finish action itself wrote nothing to the mock app
    assert {k: after[k] - before[k] for k in ("customers", "jobs", "invoices")} == {
        "customers": 1,
        "jobs": 1,
        "invoices": 1,
    }
    assert final["finish"] == {"outcome": "completed", "summary": row["summary_display"]}


@pytest.mark.tc("TC-17.6")
def test_end_turn_without_action_fails_plan_exhausted(operator_client: httpx.Client, sqlx, sp):
    """Three end_turn variants: FAILED/PLAN_EXHAUSTED, no step row for it, no verifier, no finish."""
    # variant 1: SP:NOFINISH -- end_turn after seven executed steps
    sp.use("NOFINISH")
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "FAILED" and final["failure_reason"] == "PLAN_EXHAUSTED", final
    row = _task_row(sqlx, task_id)
    steps = _steps(sqlx, task_id)
    assert len(steps) == row["step_count"] == 7, (steps, row)  # the end_turn call added no step
    exhausted = [c for c in _next_action_calls(sqlx, task_id) if c["outcome"] == "plan_exhausted"]
    assert len(exhausted) == 1 and exhausted[0]["step_id"] is None, exhausted
    assert not [s for s in steps if s["action_type"] == "finish"]
    assert _report(sqlx, task_id) is None, "the verifier must not run after PLAN_EXHAUSTED"

    # variants 2 and 3: a text-only step and an empty script -- end_turn on the first proposal call
    for name, steps_cfg in (
        ("t-17-6-text", [{"text": "done"}]),  # unrecognized key -> end_turn, no structured action
        ("t-17-6-empty", []),  # exhausted before any step -> end_turn
    ):
        sp.custom({"name": name, "extract_params": PARAMS, "steps": steps_cfg})
        tid = _submit(operator_client, NEW_INVOICE)
        fin = _wait(operator_client, tid, {"FAILED"}, timeout=90)
        assert fin["status"] == "FAILED" and fin["failure_reason"] == "PLAN_EXHAUSTED", (name, fin)
        r2 = _task_row(sqlx, tid)
        assert r2["step_count"] == 0 and _steps(sqlx, tid) == [], (name, r2)
        calls = _next_action_calls(sqlx, tid)
        assert len(calls) == 1 and calls[0]["outcome"] == "plan_exhausted" and calls[0]["step_id"] is None, (
            name,
            calls,
        )
        assert _report(sqlx, tid) is None


@pytest.mark.tc("TC-17.7")
def test_finish_cannot_complete_is_a_reason_not_evidence(operator_client: httpx.Client, sqlx, sp):
    """finish(cannot_complete): FAILED/AGENT_CANNOT_COMPLETE, the summary shown as failure_detail, no verifier."""
    reason = "The customer lookup returned several records; I cannot pick one safely."
    sp.custom(
        {
            "name": "t-17-7-cannot",
            "extract_params": PARAMS,
            "steps": [{"emit": {"type": "finish", "outcome": "cannot_complete", "summary": reason}}],
        }
    )
    task_id = _submit(operator_client, NEW_INVOICE)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=90)
    assert final["status"] == "FAILED" and final["failure_reason"] == "AGENT_CANNOT_COMPLETE", final
    assert final["failure_detail"] == reason, final["failure_detail"]

    row = _task_row(sqlx, task_id)
    assert row["finish_outcome"] == "cannot_complete" and row["failure_detail"] == reason, row
    steps = _steps(sqlx, task_id)
    assert len(steps) == 1 and steps[0]["action_type"] == "finish" and steps[0]["state"] == "succeeded", steps
    edge = [
        p if isinstance(p, dict) else json.loads(p)
        for p in (x["payload"] for x in _state_changes(sqlx, task_id))
    ]
    failed_edge = [p for p in edge if p.get("to") == "FAILED"]
    assert len(failed_edge) == 1 and failed_edge[0]["trigger"] == "finish", edge
    assert failed_edge[0]["reason_code"] == "AGENT_CANNOT_COMPLETE"
    assert _report(sqlx, task_id) is None, "cannot_complete is a reason, never verification evidence"
    assert sqlx("owner")("SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'verification.completed'", [task_id])[0]["n"] == 0


@pytest.mark.tc("TC-17.8", "TC-7.10")
def test_finish_completed_without_records_fails_verification(operator_client: httpx.Client, sqlx, sp):
    """finish(completed) as the FIRST action: VERIFYING is reached, the verifier must fail the task."""
    sp.custom(
        {
            "name": "t-17-8-norecords",
            "extract_params": PARAMS,
            "steps": [{"emit": {"type": "finish", "outcome": "completed", "summary": "Done."}}],
        }
    )
    task_id = _submit(operator_client, NEW_INVOICE)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=120)
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final

    row = _task_row(sqlx, task_id)
    assert row["finish_outcome"] == "completed", row
    steps = _steps(sqlx, task_id)
    assert len(steps) == 1 and steps[0]["action_type"] == "finish", steps
    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "fail", rep
    checks = rep["checks"] if isinstance(rep["checks"], list) else json.loads(rep["checks"])
    assert checks and any(c.get("status") in {"fail", "missing"} for c in checks), checks
    assert "Done." not in json.dumps(checks), "the finish summary is display-only, never verification evidence"
    assert sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'verification.completed'",
        [task_id],
    )[0]["n"] == 1


@pytest.mark.tc("TC-17.9")
def test_finish_rejected_after_invalid_and_never_while_pending(
    operator_client: httpx.Client, sqlx, sp
):
    """Half A: finish straight after an invalid step is an invalid step itself (finish_not_allowed), counted.
    Half B: while an approval is pending the loop never consults the model, so no finish can be proposed."""
    sp.custom(
        {
            "name": "t-17-9-afterinvalid",
            "extract_params": PARAMS,
            "steps": [
                {"emit": {"type": "navigate", "url": "https://evil.example/x", "rationale": "off-origin"}},
                {"emit": {"type": "finish", "outcome": "completed", "summary": "done"}},
            ],
        }
    )
    task_id = _submit(operator_client, NEW_INVOICE)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=90)
    assert final["status"] == "FAILED", final
    steps = _steps(sqlx, task_id)
    assert [s["action_type"] for s in steps] == ["navigate", "finish"], steps
    assert all(s["validation_result"] == "invalid" for s in steps), steps
    assert "origin_not_allowed" in _codes(steps[0]), steps[0]
    assert "finish_not_allowed" in _codes(steps[1]), steps[1]
    row = _task_row(sqlx, task_id)
    assert row["step_count"] == 2 and row["consecutive_failures"] == 2, row
    assert final["failure_reason"] == "PLAN_EXHAUSTED", final  # the script ran out; VERIFYING was never reached
    assert _report(sqlx, task_id) is None
    assert not [
        p for p in (x["payload"] for x in _state_changes(sqlx, task_id))
        if (p if isinstance(p, dict) else json.loads(p)).get("to") == "VERIFYING"
    ], "an invalid finish must never move the task"

    # half B: SP:NEW parks on the Create-customer approval; the model is not consulted while pending
    sp.use("NEW")
    tid2 = _submit(operator_client, NEW_INVOICE)
    parked = _wait(operator_client, tid2, {"AWAITING_APPROVAL"}, timeout=120)
    assert parked["status"] == "AWAITING_APPROVAL", parked
    before = _next_action_calls(sqlx, tid2)
    time.sleep(5)  # several poll cycles: absence proof, the loops poll at ~1 s
    assert _next_action_calls(sqlx, tid2) == before, "the loop proposed to the model while an approval was pending"
    assert _get(operator_client, tid2)["status"] == "AWAITING_APPROVAL"
    assert not [s for s in _steps(sqlx, tid2) if s["action_type"] == "finish"]
    # and once the decision lands, the run continues normally to its finish
    assert approve_run(operator_client, tid2)["status"] == "SUCCEEDED"
