# ruff: noqa: E501
"""TC-S.45 / TC-I.23 (plan S7a, ST-45 scope policy): the record-creation policy rules, end to end.

Umbrella over the policy rejections earlier slices' tests already prove memberwise: the customer-scoped
stock ``CUST`` run whose spurious job submit dies ``policy_rejected`` naming "outside the task scope"
(TC-8.14); a job run whose SECOND job submit is refused "already created by this task" while a corrected
retry after a failed option step still creates exactly one record (TC-8.15); and a create-after-lookup
plus an out-of-scope submit refused in one run, audited as invalid ``action.validated`` steps with ZERO
``approval.requested`` events -- a policy rejection is an invalid step, never a consolation approval
(TC-8.17). Members TC-3.6 and the unit-tier TC-8.16 are asserted in ``test_find_customer.py`` /
``test_s3_validation_tcs.py``. Synthetic data only; the BASE fixture resets the mock DB per test.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
MOCK = "http://mock-app:8081"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

LOGIN_STEPS: list[dict[str, Any]] = [
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Username"},
            "value_ref": "mock_app_username",
            "rationale": "log in",
        }
    },
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


def _script(
    name: str,
    scope: str,
    customer: dict[str, Any] | None,
    steps: list[dict[str, Any]],
    job: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "name": f"s7a-st45-{name}",
        "extract_params": {
            "requested_scope": scope,
            "customer": customer,
            # scope >= job requires a description (params_rules.build_task_params), else intake fails
            # the task INSUFFICIENT_TASK_DETAILS before any step runs
            "job": job,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": LOGIN_STEPS + steps,
        "faults": [],
    }


def _job_attempt() -> list[dict[str, Any]]:
    """One full new-job submit block: open the form, pick a customer option, describe, click create."""
    return [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs/new", "rationale": "open new-job form"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
    ]


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_terminal(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, "AWAITING_APPROVAL with no pending approval row"
            a = pend[0]
            r = client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _invalid_steps(sqlx, task_id: uuid.UUID) -> list[Any]:
    return sqlx("owner")(
        "SELECT seq, validation_errors FROM task_steps WHERE task_id = %s AND validation_result = 'invalid' ORDER BY seq",
        [str(task_id)],
    )


def _errors(row: dict[str, Any]) -> list[dict[str, Any]]:
    errs = row["validation_errors"]
    if isinstance(errs, str):
        errs = json.loads(errs)
    return list(errs or [])


def _codes(rows: list[Any]) -> list[str]:
    return [e["code"] for r in rows for e in _errors(r)]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")("SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')")
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel",
                    json={},
                    headers={"X-CSRF-Token": operator_client.csrf_token},  # type: ignore[attr-defined]
                )


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-S.45", "TC-I.23")
def test_st45_out_of_scope_create_never_opens_an_approval(operator_client: httpx.Client, sqlx, sp, mock_api):
    """TC-8.14 lever (stock ``CUST`` script): a customer-scoped run that reaches beyond its scope --
    selecting a customer and clicking *Create job* -- is refused by scope policy: its OWN customer approval
    is consumed, the rejection is one invalid ``policy_rejected`` step, and zero job rows are written."""
    sp.use("CUST")
    before = mock_api.counts()
    t = _submit(operator_client, "Create a new customer Beta Heating")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    invalid = _invalid_steps(sqlx, t)
    assert len(invalid) == 1 and _codes(invalid) == ["policy_rejected"], invalid
    msgs = " ".join(f"{e.get('code')}:{e.get('message')}" for r in invalid for e in _errors(r))
    assert "outside the task scope" in msgs, msgs
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert appr == 1, appr  # only the customer creation approval -- the job submit never asked
    after = mock_api.counts()
    assert after["jobs"] == before["jobs"] and after["customers"] == before["customers"] + 1, (before, after)


@pytest.mark.tc("TC-S.45", "TC-I.23", "TC-8.15")
def test_st45_duplicate_create_after_corrected_retry(operator_client: httpx.Client, sqlx, sp, mock_api):
    """TC-8.15: a not-present option fails the first submit (``option_not_found``, no record made); the
    corrected submit creates exactly one job behind one approval; a SECOND job submit is refused
    ``already created by this task``. Two invalid steps, one new row, one approval."""
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs/new", "rationale": "open new-job form"}},
        {
            "emit": {
                "type": "select",
                "target": {"role": "combobox", "name": "Customer"},
                "option": "99999",
                "rationale": "an option that is not present",
            }
        },
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "corrected submit"}},
    ] + _job_attempt() + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs", "rationale": "recovery before finish"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Job created once."}},
    ]
    sp.custom(_script("dup", "job", {"name": "Acme Plumbing"}, steps, {"description": "boiler repair"}), name="st45dup")
    before = mock_api.counts()
    t = _submit(operator_client, "Create a job for Acme Plumbing")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    invalid = _invalid_steps(sqlx, t)
    assert _codes(invalid) == ["option_not_found", "policy_rejected"], invalid
    msgs = " ".join(f"{e.get('code')}:{e.get('message')}" for r in invalid for e in _errors(r))
    assert "already created by this task" in msgs, msgs
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert appr == 1, appr
    after = mock_api.counts()
    assert after["jobs"] == before["jobs"] + 1 and after["customers"] == before["customers"], (before, after)


@pytest.mark.tc("TC-S.45", "TC-I.23", "TC-8.17")
def test_st45_policy_rejections_leave_the_approval_queue_empty(
    operator_client: httpx.Client, sqlx, sp, mock_api
):
    """TC-8.17 framing: both refusals in ONE run -- creating a customer after a one-match lookup, and an
    out-of-scope job submit -- land as invalid ``action.validated`` audit events carrying their reasons and
    produce ZERO ``approval.requested`` events: the human queue is exactly what policy intended (empty)."""
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open new-customer form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Acme Plumbing"}},
        {
            "emit": {
                "type": "click",
                "target": {"role": "button", "name": "Create customer"},
                "rationale": "create after a matching lookup",
            }
        },
    ] + _job_attempt() + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "recovery before finish"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Both creates refused by policy."}},
    ]
    sp.custom(_script("both", "customer", {"name": "acme plumbing"}, steps), name="st45both")
    before = mock_api.counts()
    t = _submit(operator_client, "Create a new customer Acme Plumbing")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    invalid = _invalid_steps(sqlx, t)
    assert _codes(invalid) == ["policy_rejected", "policy_rejected"], invalid
    msgs = " ".join(f"{e.get('code')}:{e.get('message')}" for r in invalid for e in _errors(r))
    assert "outside the task scope" in msgs and "lookup with zero matches" in msgs, msgs
    events = sqlx("owner")("SELECT event_type, payload FROM audit_events WHERE task_id = %s ORDER BY seq", [str(t)])
    assert not [e for e in events if e["event_type"] == "approval.requested"], events
    def _payload(e: dict[str, Any]) -> dict[str, Any]:
        return e["payload"] if isinstance(e["payload"], dict) else json.loads(e["payload"])

    rejects = [
        e
        for e in events
        if e["event_type"] == "action.validated"
        and _payload(e)["result"] == "invalid"
        and any(x["code"] == "policy_rejected" for x in _payload(e)["errors"])
    ]
    assert len(rejects) == 2, events
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert appr == 0, appr
    items = operator_client.get("/api/approvals", params={"task_id": str(t)}).json()["items"]
    assert items == [], items
    assert mock_api.counts() == before
