# ruff: noqa: E501
"""S7a intake and parameterization (QA §2.4 family 2): TC-2.1, 2.3+2.6, 2.9, 2.10, 2.14, 2.20, 2.24.

Assertions are on DB rows, audit events, mock-app counts and TAP records -- never on log lines.
``SP:*`` switching goes through the ``sp`` fixture (tests/fixtures/plugins/scripts.py); scripted-provider
fault/extraction payloads here use the SP:custom extensions of ``providers/fake.py`` (``extract_by_instruction``,
purpose-filtered ``at_call`` faults, ``sleep`` faults).
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

EXIST_INSTR = (
    "Create a new job with description boiler repair for customer Acme Plumbing "
    "and a draft invoice for 450.00 USD"
)
CUST_INSTR = "find or create customer Beta Heating"


def _j(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _row(sqlx: Any, task_id: uuid.UUID, columns: str) -> dict[str, Any]:
    return sqlx("owner")(f"SELECT {columns} FROM tasks WHERE id = %s", [str(task_id)])[0]


def _audit(sqlx: Any, task_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        {"event_type": r["event_type"], "payload": _j(r["payload"])}
        for r in sqlx("owner")(
            "SELECT event_type, payload FROM audit_events WHERE task_id = %s ORDER BY seq",
            [str(task_id)],
        )
    ]


def _model_calls(sqlx: Any, task_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in sqlx("owner")(
            # id is a UUID, not a sequence: creation order lives in created_at (sibling files ORDER BY the same).
            "SELECT outcome, purpose, step_id FROM model_calls WHERE task_id = %s ORDER BY created_at, id",
            [str(task_id)],
        )
    ]


def _wait_until(fn: Callable[[], Any], *, desc: str, timeout: float = 120) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.25)
    raise AssertionError(f"timeout waiting for {desc}")


def _submit(client: httpx.Client, instruction: str, **extra: Any) -> httpx.Response:
    body: dict[str, Any] = {"instruction": instruction, "target_profile": PROFILE, **extra}
    return client.post("/api/tasks", json=body, headers={"X-CSRF-Token": client.csrf_token})


def _status(client: httpx.Client, task_id: uuid.UUID) -> str:
    return client.get(f"/api/tasks/{task_id}").json()["status"]


def _wait_status(
    client: httpx.Client, task_id: uuid.UUID, want: str, timeout: float = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last = client.get(f"/api/tasks/{task_id}").json()
        if last["status"] == want or last["status"] in TERMINAL:
            return last
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {want}; last={last}")


def _approve_until(
    client: httpx.Client, task_id: uuid.UUID, *, timeout: float = 150
) -> dict[str, Any]:
    """Drive to terminal, approving every sensitive proposal; returns the final task view."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = client.get(f"/api/tasks/{task_id}").json()
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
            pending = [a for a in items if a["status"] == "pending"]
            assert pending, f"no pending approval for {task_id}"
            r = client.post(
                f"/api/approvals/{pending[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pending[0]["payload_hash"]},
                headers={"X-CSRF-Token": client.csrf_token},
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.3)
    raise AssertionError(f"run did not finish; last={client.get(f'/api/tasks/{task_id}').json()}")


def _counts(mock_url: str, token: str) -> dict[str, Any]:
    return httpx.get(
        f"{mock_url}/__test__/counts", headers={"X-Test-Token": token}, timeout=30
    ).json()


def _no_worker_activity(tap: Any, *task_ids: uuid.UUID) -> None:
    """No context was ever created (``POST /v1/contexts``) and no RPC addressed a context of these tasks.

    The scheduler's read-only health probe (``GET /v1/contexts``) traverses TAP continuously and is benign;
    other, unrelated tasks' context traffic is excluded by construction (they are drained inside their tests).
    """
    bad = [
        r
        for r in tap.records()
        if (r["method"] == "POST" and r["path"] == "/v1/contexts")
        or any(str(t) in r["path"] for t in task_ids)
    ]
    assert not bad, bad


_EXIST_PAYLOAD: dict[str, Any] = {
    "name": "s7a-custom-exist",
    "extract_params": {
        "requested_scope": "invoice",
        "customer": {"name": "Acme Plumbing"},
        "job": {"description": "boiler repair"},
        "invoice": {"amount": "450.00", "currency": "USD"},
        "unsupported_intent": None,
    },
    "steps": [],
    "faults": [],
}


@pytest.mark.tc("TC-2.1")
def test_i2_01_201_pending_then_extraction_completes(
    operator_client: httpx.Client, sqlx, sp, mock_url, stack
):
    """201 returns PENDING with params=null and zero model calls; the delayed extraction then lands in exact audit order."""
    sp.custom({**_EXIST_PAYLOAD, "faults": [{"sleep": 5.0, "purpose": "param_extraction"}]})
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    r = _submit(operator_client, EXIST_INSTR)
    assert r.status_code == 201, r.text
    assert r.headers.get("location"), "201 must carry Location"
    task_id = uuid.UUID(r.json()["id"])
    assert r.json()["status"] == "PENDING" and r.json()["params"] is None

    row = _row(sqlx, task_id, "status, params")
    assert row["status"] == "PENDING" and _j(row["params"]) is None, (
        "no params write inside the request"
    )
    assert _model_calls(sqlx, task_id) == [], "zero model calls during the request"
    assert [
        a["event_type"] for a in _audit(sqlx, task_id) if a["event_type"] == "task.created"
    ] == ["task.created"]

    _wait_until(
        lambda: _j(_row(sqlx, task_id, "params")["params"]) is not None,
        desc="params persisted after the delayed extraction",
    )
    _wait_status(operator_client, task_id, "RUNNING")

    events = _audit(sqlx, task_id)
    seq = [e["event_type"] for e in events]
    created = seq.index("task.created")
    extraction = next(
        i
        for i, e in enumerate(events)
        if e["event_type"] == "model.called" and e["payload"].get("purpose") == "param_extraction"
    )
    extracted = seq.index("task.params_extracted")
    running = next(
        i
        for i, e in enumerate(events)
        if e["event_type"] == "task.state_changed"
        and e["payload"].get("to") == "RUNNING"
        and e["payload"].get("from") == "PENDING"
    )
    assert created < extraction < extracted < running, seq
    assert events[extracted]["payload"]["scope"] == "invoice"
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    assert after == before, "intake alone never touches the mock app"

    # drain the lingering run (steps=[] -> find pre-step, then PLAN_EXHAUSTED) so its RPCs never leak
    # into a later test's TAP window (S7a test-hygiene rule: every test ends its tasks terminal).
    final = _wait_status(operator_client, task_id, "FAILED")
    assert final["failure_reason"] == "PLAN_EXHAUSTED", final


@pytest.mark.tc("TC-2.3", "TC-2.6", "TC-8.14")
def test_i2_03_06_customer_scope_run_never_records_beyond_it(
    operator_client: httpx.Client, sqlx, sp, mock_url, stack
):
    """SP:CUST end to end: customer created and verified only; the scripted job-create submit is policy-rejected, not executed."""
    sp.use("cust")
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    r = _submit(operator_client, CUST_INSTR)
    task_id = uuid.UUID(r.json()["id"])
    final = _approve_until(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", (final["status"], final.get("failure_reason"))

    params = _j(_row(sqlx, task_id, "params")["params"])
    assert params["scope"] == "customer", params
    assert "job" not in params and "invoice" not in params, params
    assert final["params"]["scope"] == "customer"

    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    assert after["customers"] - before["customers"] == 1
    assert after["jobs"] == before["jobs"] and after["invoices"] == before["invoices"], (
        "out-of-scope record creation reached the mock app"
    )
    kinds = {
        r["kind"]
        for r in sqlx("owner")("SELECT kind FROM task_records WHERE task_id = %s", [str(task_id)])
    }
    assert kinds == {"customer"}

    reports = sqlx("owner")(
        "SELECT overall, checks FROM verification_reports WHERE task_id = %s", [str(task_id)]
    )
    assert len(reports) == 1 and reports[0]["overall"] == "pass"
    checks = _j(reports[0]["checks"])
    assert {c["record"] for c in checks} <= {"customer", "task"}, checks
    assert any(c["record"] == "customer" for c in checks), checks

    rejected = sqlx("owner")(
        "SELECT action_type, validation_result, validation_errors FROM task_steps "
        "WHERE task_id = %s AND validation_result = 'invalid'",
        [str(task_id)],
    )
    hits = [
        s
        for s in rejected
        if any(e.get("code") == "policy_rejected" for e in (_j(s["validation_errors"]) or []))
        and s["action_type"] == "click"
    ]
    assert len(hits) == 1, rejected
    assert any(
        e["event_type"] == "action.validated"
        and e["payload"]["result"] == "invalid"
        and any(x.get("code") == "policy_rejected" for x in e["payload"]["errors"])
        for e in _audit(sqlx, task_id)
    )


@pytest.mark.tc("TC-2.9", "TC-2.24")
def test_i2_09_24_scope_screen_fails_closed_with_zero_model_calls(
    operator_client: httpx.Client, sqlx, sp, mock_url, stack, tap
):
    """Every screen word and off-profile URL/host: FAILED/UNSUPPORTED_REQUEST, no model call, no context, no mock-app change."""
    sp.use("exist")
    tap.clear()
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    instructions = [
        "email the invoice to Acme",
        "pay the invoice",
        "delete customer Acme",
        "update customer Acme",
        "create a customer at https://evil.example.test/customers/new",
        "create a job for Acme for boiler repair, remove old flue",  # TC-2.24 accepted false positive
        "update the notes on the job",  # TC-2.24 accepted false positive
    ]
    ids: list[uuid.UUID] = []
    for instruction in instructions:
        r = _submit(operator_client, instruction)
        assert r.status_code == 201, r.text
        task_id = uuid.UUID(r.json()["id"])
        ids.append(task_id)
        assert r.json()["status"] == "PENDING"
        final = _wait_status(operator_client, task_id, "FAILED")
        assert final["failure_reason"] == "UNSUPPORTED_REQUEST", (instruction, final)
        row = _row(sqlx, task_id, "params, intake_attempts")
        assert _j(row["params"]) is None, instruction
        assert _model_calls(sqlx, task_id) == [], (
            f"{instruction}: the screen must precede the model"
        )
        refusal = [
            e
            for e in _audit(sqlx, task_id)
            if e["event_type"] == "task.state_changed"
            and e["payload"].get("reason_code") == "UNSUPPORTED_REQUEST"
        ]
        assert len(refusal) == 1 and "screen_match" in refusal[0]["payload"], (instruction, refusal)
        assert (
            sqlx("owner")(
                "SELECT count(*) AS n FROM task_records WHERE task_id = %s", [str(task_id)]
            )[0]["n"]
            == 0
        )

    _no_worker_activity(tap, *ids)
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    assert after == before, (before, after)


@pytest.mark.tc("TC-2.10")
def test_i2_10_model_reports_unsupported_intent(
    operator_client: httpx.Client, sqlx, sp, stack, tap
):
    """An instruction that passes the screen but extracts unsupported_intent=email fails with no context created."""
    sp.custom(
        {
            "name": "s7a-custom-intent",
            "extract_params": {
                "requested_scope": "invoice",
                "customer": {"name": "Acme Plumbing"},
                "invoice": {"amount": "450.00", "currency": "USD"},
                "unsupported_intent": "email",
            },
            "steps": [],
            "faults": [],
        }
    )
    tap.clear()
    r = _submit(operator_client, "prepare a quarterly summary for Acme Plumbing")
    task_id = uuid.UUID(r.json()["id"])
    final = _wait_status(operator_client, task_id, "FAILED")
    assert final["failure_reason"] == "UNSUPPORTED_REQUEST", final
    assert _j(_row(sqlx, task_id, "params")["params"]) is None
    calls = _model_calls(sqlx, task_id)
    assert (
        len(calls) == 1
        and calls[0]["purpose"] == "param_extraction"
        and calls[0]["step_id"] is None
    )
    _no_worker_activity(tap, task_id)


@pytest.mark.tc("TC-2.14")
def test_i2_14a_refusal_is_terminal_in_one_attempt(operator_client: httpx.Client, sqlx, sp):
    sp.custom(
        {
            **_EXIST_PAYLOAD,
            "faults": [{"at_call": 1, "purpose": "param_extraction", "raise": "ProviderRefusal"}],
        }
    )
    r = _submit(operator_client, EXIST_INSTR)
    task_id = uuid.UUID(r.json()["id"])
    final = _wait_status(operator_client, task_id, "FAILED")
    assert final["failure_reason"] == "UNSUPPORTED_REQUEST", final
    row = _row(sqlx, task_id, "intake_attempts, intake_last_error, params")
    assert (
        row["intake_attempts"] == 1
        and row["intake_last_error"] == "provider"
        and _j(row["params"]) is None
    )
    calls = _model_calls(sqlx, task_id)
    assert [c["outcome"] for c in calls] == ["provider_error"] and all(
        c["step_id"] is None for c in calls
    )


@pytest.mark.tc("TC-2.14")
def test_i2_14b_malformed_exhausts_after_three_attempts(operator_client: httpx.Client, sqlx, sp):
    """Script returns no params at all: exactly three attempts, fast lease-released retries, then INSUFFICIENT_TASK_DETAILS."""
    sp.custom({"name": "s7a-custom-empty", "extract_params": None, "steps": [], "faults": []})
    started = time.monotonic()
    r = _submit(operator_client, EXIST_INSTR)
    task_id = uuid.UUID(r.json()["id"])
    final = _wait_status(operator_client, task_id, "FAILED")
    assert final["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", final
    row = _row(sqlx, task_id, "intake_attempts, intake_last_error, params")
    assert row["intake_attempts"] == 3 and row["intake_last_error"] == "malformed", row
    assert _j(row["params"]) is None
    assert len(_model_calls(sqlx, task_id)) == 3
    assert time.monotonic() - started < 60, "retries waited the lease TTL instead of releasing it"


@pytest.mark.tc("TC-2.14")
def test_i2_14c_two_malformed_then_success(operator_client: httpx.Client, sqlx, sp):
    sp.custom(
        {
            **_EXIST_PAYLOAD,
            "faults": [
                {"at_call": 1, "purpose": "param_extraction", "emit_raw": "}}} not json {{{"},
                {"at_call": 2, "purpose": "param_extraction", "emit_raw": "<html>error</html>"},
            ],
        }
    )
    r = _submit(operator_client, EXIST_INSTR)
    task_id = uuid.UUID(r.json()["id"])
    params = _wait_until(
        lambda: _j(_row(sqlx, task_id, "params")["params"]),
        desc="params persisted on intake attempt 3",
    )
    assert params["scope"] == "invoice"
    row = _row(sqlx, task_id, "intake_attempts, status")
    assert row["intake_attempts"] == 3
    outcomes = [c["outcome"] for c in _model_calls(sqlx, task_id)]
    assert outcomes[:3] == ["extraction"] * 3, outcomes
    final = _wait_status(operator_client, task_id, "FAILED")  # drain the steps=[] run
    assert final["failure_reason"] == "PLAN_EXHAUSTED", final


@pytest.mark.tc("TC-2.20")
def test_i2_20_instruction_conditional_extraction(
    operator_client: httpx.Client, sqlx, sp, mock_url, stack, tap
):
    """One script, four instructions: missing amount / missing description fail INSUFFICIENT with no browser; valid scopes persist, the over-scope amount is dropped."""
    sp.custom(
        {
            "name": "s7a-custom-byinstruction",
            "extract_by_instruction": [
                {  # "invoice 50" alongside a job scope: the amount is beyond scope and must not reach params
                    "contains": ["and invoice 50"],
                    "params": {
                        "requested_scope": "job",
                        "customer": {"name": "Acme Plumbing"},
                        "job": {"description": "boiler repair"},
                        "unsupported_intent": None,
                    },
                },
                {  # "create a draft invoice for Acme": invoice scope, but no amount -> INSUFFICIENT
                    "contains": ["draft invoice"],
                    "params": {
                        "requested_scope": "invoice",
                        "customer": {"name": "Acme"},
                        "invoice": {"currency": "USD"},
                        "unsupported_intent": None,
                    },
                },
                {  # "create a job for Acme": job scope, no description -> INSUFFICIENT
                    "contains": ["create a job for Acme"],
                    "params": {
                        "requested_scope": "job",
                        "customer": {"name": "Acme"},
                        "unsupported_intent": None,
                    },
                },
                {  # catch-all: the valid customer-only instruction
                    "params": {
                        "requested_scope": "customer",
                        "customer": {"name": "Beta Heating"},
                        "unsupported_intent": None,
                    },
                },
            ],
            "steps": [],
            "faults": [],
        }
    )
    tap.clear()
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])

    insufficient_ids: list[uuid.UUID] = []
    for instruction in ("create a draft invoice for Acme", "create a job for Acme"):
        r = _submit(operator_client, instruction)
        task_id = uuid.UUID(r.json()["id"])
        insufficient_ids.append(task_id)
        final = _wait_status(operator_client, task_id, "FAILED")
        assert final["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", (instruction, final)
        assert _j(_row(sqlx, task_id, "params")["params"]) is None
        assert (
            sqlx("owner")(
                "SELECT count(*) AS n FROM task_records WHERE task_id = %s", [str(task_id)]
            )[0]["n"]
            == 0
        )

    _no_worker_activity(tap, *insufficient_ids)
    assert _counts(mock_url, stack.env["MOCK_TEST_TOKEN"]) == before

    r = _submit(operator_client, CUST_INSTR)
    cust_id = uuid.UUID(r.json()["id"])
    params = _wait_until(
        lambda: _j(_row(sqlx, cust_id, "params")["params"]), desc="customer-scope params"
    )
    assert params["scope"] == "customer" and "job" not in params and "invoice" not in params, params

    r = _submit(operator_client, "create a job for Acme for boiler repair and invoice 50")
    job_id = uuid.UUID(r.json()["id"])
    params = _wait_until(
        lambda: _j(_row(sqlx, job_id, "params")["params"]), desc="job-scope params"
    )
    assert params["scope"] == "job", params
    assert params["job"]["description"] == "boiler repair"
    assert "invoice" not in params, params  # the over-scope amount was dropped, not stored
    assert params["customer"]["name_normalized"] == "acme plumbing"

    # drain both runs (steps=[] -> find pre-step, then PLAN_EXHAUSTED) so no RPC leaks into a later test
    for tid in (cust_id, job_id):
        assert _wait_status(operator_client, tid, "FAILED")["failure_reason"] == "PLAN_EXHAUSTED"
