# ruff: noqa: E501
"""TC-7.3 / TC-7.5 / TC-7.20 / TC-26.1 (plan S7a): the verifier's check matrix and heartbeat under real runs.

The verifier reports exactly the checks its params license and no more -- an out-of-scope *record row* on a
customer-scoped task fails only ``task/no_out_of_scope_records`` and never a safety violation (7.3a runs the
rejection that prevents the row, 7.3b injects one the guard would have allowed through); a record edited out from
under the task after execution fails ``job/references_customer`` with the DB-observed id while everything the task
itself wrote still passes (7.5); a terminal report is immutable -- ``verifier_complete`` on a SUCCEEDED task
returns ``false`` and rewrites nothing (7.20); and a healthy verifier beats on ``service_heartbeats`` well inside
the overdue threshold, so ``/ready`` reads ok and the console shows no overdue flag (26.1).

Tests that need the verifier parked run it stopped (``kill.stop``) and drive the task to VERIFYING by hand; each
starts it again in a ``finally`` so the stack never leaks a dead verifier into the next test.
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


def drive_to_verifying(client: httpx.Client, task_id: str, timeout: float = 180) -> None:
    """Approve every pending approval until the task parks in VERIFYING -- with the verifier container stopped,
    VERIFYING is stable and the injected failure input is race-free."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == "VERIFYING":
            return
        assert t["status"] not in TERMINAL, t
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
    raise AssertionError(f"task never reached VERIFYING; last={_get(client, task_id)}")


def _steps(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, action_type, validation_result, validation_errors FROM task_steps"
        " WHERE task_id = %s ORDER BY seq",
        [task_id],
    )


def _records(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT kind, record_id, step_id FROM task_records WHERE task_id = %s ORDER BY kind", [task_id]
    )


def _report(sqlx: Any, task_id: str) -> dict[str, Any] | None:
    rows = sqlx("owner")(
        "SELECT overall, safety_violation, verifier_identity, started_at, checks FROM verification_reports"
        " WHERE task_id = %s",
        [task_id],
    )
    return rows[0] if rows else None


def _checks(rep: dict[str, Any]) -> list[dict[str, Any]]:
    raw = rep["checks"]
    checks = json.loads(raw) if isinstance(raw, str) else raw
    assert isinstance(checks, list)
    return checks


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-7.3", "TC-4.5")
def test_customer_scope_report_and_policy_rejected_out_of_scope_step(
    operator_client: httpx.Client, sqlx, sp, mock_api
):
    """CUST: the job-creation click is rejected fail-closed (no approval, no execution, policy_rejected); the
    verifier then checks only customer + task records -- and passes, because nothing out of scope was written."""
    sp.use("CUST")
    before = mock_api.request("GET", "/__test__/counts").json()
    task_id = _submit(operator_client, NEW_CUSTOMER)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final

    job_clicks = [
        s
        for s in _steps(sqlx, task_id)
        if s["action_type"] == "click" and s["validation_result"] == "invalid"
    ]
    assert len(job_clicks) == 1, job_clicks
    errs = json.loads(job_clicks[0]["validation_errors"]) if isinstance(job_clicks[0]["validation_errors"], str) else job_clicks[0]["validation_errors"]
    assert [e["code"] for e in errs] == ["policy_rejected"], errs
    assert "outside the task scope" in errs[0]["message"], errs
    assert sqlx("owner")(
        "SELECT count(*) AS n FROM approvals WHERE task_id = %s", [task_id]
    )[0]["n"] == 1, "the rejected creation must never have asked for an approval"
    after = mock_api.request("GET", "/__test__/counts").json()
    assert {k: after[k] - before[k] for k in ("customers", "jobs", "invoices")} == {
        "customers": 1,
        "jobs": 0,
        "invoices": 0,
    }, (before, after)

    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "pass" and not rep["safety_violation"], rep
    checks = _checks(rep)
    assert {c["record"] for c in checks} <= {"customer", "task"}, checks
    assert all(c["status"] == "pass" for c in checks), checks
    names = {(c["record"], c["check"]) for c in checks}
    assert ("task", "no_out_of_scope_records") in names, names
    assert not any(rec == "job" for rec, _ in names) and not any(rec == "invoice" for rec, _ in names), names
    assert {r["kind"] for r in _records(sqlx, task_id)} == {"customer"}, _records(sqlx, task_id)


@pytest.mark.tc("TC-7.3")
def test_injected_out_of_scope_record_fails_only_the_scope_check(operator_client: httpx.Client, sqlx, sp, kill):
    """A job row injected onto the customer task (a row the live guard refused to write) is an out-of-scope
    RECORD: no_out_of_scope_records fails with the foreign kind; it is not a safety violation.

    ``task_records`` is frozen once verification starts (guard B7), so the injection happens while the task
    still parks on its only approval -- pre-verification, where the column is writable -- and is then carried,
    frozen, into the verifier's own re-read."""
    kill.stop("verifier")
    try:
        sp.use("CUST")
        task_id = _submit(operator_client, NEW_CUSTOMER)
        _wait(operator_client, task_id, {"AWAITING_APPROVAL"})

        free = sqlx("owner")(
            "SELECT id FROM task_steps WHERE task_id = %s AND id NOT IN"
            " (SELECT step_id FROM task_records WHERE task_id = %s AND step_id IS NOT NULL)"
            " ORDER BY seq LIMIT 1",
            [task_id, task_id],
        )
        assert free, "every step already owns a record row?"
        sqlx("owner")(
            "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at, observed_at)"
            " VALUES (%s::uuid, %s::uuid, 'job', '99', now(), now())",
            [task_id, str(free[0]["id"])],
        )
        # keep the display mirror honest (guard 0003: created_records stays owner-writable until VERIFYING),
        # so the only anomaly the verifier sees is the foreign KIND itself, not a UI-truth gap
        sqlx("owner")(
            "UPDATE tasks SET created_records = created_records || %s::jsonb WHERE id = %s",
            [json.dumps([{"kind": "job", "id": "99"}]), task_id],
        )
        appr = _pending_approval(operator_client, task_id)
        r = operator_client.post(
            f"/api/approvals/{appr['id']}/decision",
            json={"decision": "approve", "payload_hash": appr["payload_hash"]},
            headers=_csrf(operator_client),
        )
        assert r.status_code == 200, r.text
    finally:
        kill.start("verifier")

    final = _wait(operator_client, task_id, {"FAILED"}, timeout=150)
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final
    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "fail", rep
    assert not rep["safety_violation"], "a foreign record kind in the DB is a scope failure, not a safety one"
    checks = _checks(rep)
    failing = [c for c in checks if c["status"] != "pass"]
    assert [(c["record"], c["check"]) for c in failing] == [("task", "no_out_of_scope_records")], checks
    assert "job" in json.dumps(failing[0]["actual"]), failing[0]
    assert sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'safety.violation'", [task_id]
    )[0]["n"] == 0


@pytest.mark.tc("TC-7.5")
def test_record_edited_after_execution_fails_references_customer(
    operator_client: httpx.Client, sqlx, sp, kill, mock_owner, mock_ro
):
    """The job's customer link is steered to a seeded id after the task ran: the verifier's own re-read exposes
    the mismatch (expected = the id the task created, actual = what the DB holds now); the run still fails closed."""
    kill.stop("verifier")
    try:
        sp.use("NEW")
        task_id = _submit(operator_client, NEW_INVOICE)
        drive_to_verifying(operator_client, task_id)
        recs = {r["kind"]: r["record_id"] for r in _records(sqlx, task_id)}
        assert {"customer", "job", "invoice"} <= set(recs), recs
        other = mock_ro("SELECT id FROM verify.customers WHERE id <> %s ORDER BY id LIMIT 1", [recs["customer"]])[0]["id"]
        mock_owner("UPDATE public.jobs SET customer_id = %s WHERE id = %s", [other, recs["job"]])
    finally:
        kill.start("verifier")

    final = _wait(operator_client, task_id, {"FAILED"}, timeout=150)
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final
    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "fail" and not rep["safety_violation"], rep
    checks = _checks(rep)
    failing = [c for c in checks if c["status"] != "pass"]
    assert [(c["record"], c["check"]) for c in failing] == [("job", "references_customer")], checks
    assert str(failing[0]["expected"]) == str(recs["customer"]), failing[0]
    assert str(failing[0]["actual"]) == str(other), failing[0]
    assert sum(1 for c in checks if c["status"] == "pass") >= 6, checks


@pytest.mark.tc("TC-7.20")
def test_terminal_report_cannot_be_rewritten(operator_client: httpx.Client, sqlx, sp):
    """verifier_complete() on a SUCCEEDED task refuses (false) and leaves the report byte-identical."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "pass", rep
    snapshot = {k: str(rep[k]) for k in ("overall", "safety_violation", "verifier_identity", "started_at", "checks")}

    rows = sqlx("bp_verifier")(
        "SELECT verifier_complete(%s::uuid, CAST('fail' AS verification_overall), false, '[]'::jsonb,"
        " 'tamper-attempt', now()) AS ok",
        [task_id],
    )
    assert rows[0]["ok"] is False, "a definer call must not overwrite a terminal report"

    after = _report(sqlx, task_id)
    assert after is not None
    assert {k: str(after[k]) for k in snapshot} == snapshot, after
    assert sqlx("owner")(
        "SELECT status FROM tasks WHERE id = %s", [task_id]
    )[0]["status"] == "SUCCEEDED", "the task itself must be untouched too"


@pytest.mark.tc("TC-26.1")
def test_verifier_heartbeat_keeps_ready_green(operator_client: httpx.Client, api_probe, sqlx, sp):
    """A beating verifier idles its heartbeat past the poll cadence: /ready ok, no overdue flag on a done task."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    beat = sqlx("owner")(
        "SELECT beat_at FROM service_heartbeats WHERE service = 'verifier' ORDER BY beat_at DESC LIMIT 1"
    )
    assert beat, "no verifier heartbeat row after a completed run"
    first = beat[0]["beat_at"]
    time.sleep(12)  # > the 10 s idle cadence: proof the beat is time-driven, not only event-driven
    later = sqlx("owner")(
        "SELECT beat_at FROM service_heartbeats WHERE service = 'verifier' ORDER BY beat_at DESC LIMIT 1"
    )[0]["beat_at"]
    assert later > first, (first, later)

    code, body = api_probe("/ready")  # root endpoint: not proxied by the edge, probed inside the api container
    assert code == 200, body
    assert body["checks"]["verifier"] == "ok"

    assert sqlx("owner")(
        "SELECT verification_overdue_at FROM tasks WHERE id = %s", [task_id]
    )[0]["verification_overdue_at"] is None
    assert _get(operator_client, task_id)["verification_overdue"] is False
