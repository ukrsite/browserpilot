# ruff: noqa: E501
"""TC-A.15 / TC-A.16 / TC-A.18 / TC-A.24 / TC-A.29 / TC-18.9 / TC-19.2 (plan S7a): intake outcomes.

Extraction gaps map to the exact failure reason (INSUFFICIENT_TASK_DETAILS / UNSUPPORTED_REQUEST), an
ambiguous customer name blocks and an email disambiguates, one-active-per-profile queueing plus
Idempotency-Key replay hold, customer scope never lets a job/invoice be created, a second create inside
one task is policy-rejected, invoice numbers are deterministic across mock resets, and the steps
pagination walks the whole run without gaps. Synthetic data only.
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


def _script(steps: list[dict[str, Any]], extract: dict[str, Any]) -> dict[str, Any]:
    return {"name": "s7a-intake", "extract_params": extract, "steps": LOGIN_STEPS + steps, "faults": []}


def _extract(scope: str = "customer", **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "requested_scope": scope,
        "customer": {"name": "Beta Heating"},
        "job": None,
        "invoice": None,
        "unsupported_intent": None,
    }
    base.update(kw)
    return base


def _submit(client: httpx.Client, instruction: str, key: str | None = None) -> uuid.UUID:
    headers = {"X-CSRF-Token": client.csrf_token}  # type: ignore[attr-defined]
    if key:
        headers["Idempotency-Key"] = key
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=headers
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_status(client: httpx.Client, task_id: uuid.UUID, want: set[str], timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in want:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached {want}; last={_get(client, task_id)}")


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 300) -> dict[str, Any]:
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


def _plan_state(sqlx, task_id: uuid.UUID) -> dict[str, Any]:
    raw = sqlx("owner")("SELECT plan_state FROM tasks WHERE id = %s", [str(task_id)])[0]["plan_state"]
    return raw if isinstance(raw, dict) else json.loads(raw or "{}")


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


@pytest.mark.tc("TC-A.15")
def test_extraction_gaps_map_to_exact_failure_reasons(operator_client: httpx.Client, sqlx, sp):
    """A schema-valid extraction missing a scope-required field fails INSUFFICIENT_TASK_DETAILS, an
    unsupported intent fails UNSUPPORTED_REQUEST, both before any browser step runs, and a complete
    extraction persists exactly the cumulative params. tasks.params stays NULL on the failures."""
    variants: list[tuple[dict[str, Any], str]] = [
        (_script([], _extract(customer={"name": None})), "INSUFFICIENT_TASK_DETAILS"),
        (_script([], _extract("job", customer={"name": "Beta Heating"}, job={"description": None})), "INSUFFICIENT_TASK_DETAILS"),
        (
            _script(
                [],
                _extract(
                    "invoice",
                    job={"description": "boiler repair"},
                    invoice={"amount": None, "currency": "USD"},
                ),
            ),
            "INSUFFICIENT_TASK_DETAILS",
        ),
        (_script([], _extract(unsupported_intent="send")), "UNSUPPORTED_REQUEST"),
    ]
    for i, (payload, reason) in enumerate(variants):
        sp.custom(payload, name=f"intake-a15-{i}")
        t = _submit(operator_client, "Do the thing")
        done = _wait_status(operator_client, t, {"FAILED"})
        assert done["failure_reason"] == reason, (i, done)
        row = sqlx("owner")("SELECT params FROM tasks WHERE id = %s", [str(t)])[0]
        assert row["params"] is None, row
        steps = sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [str(t)])[0]["n"]
        assert steps == 0, steps

    # a complete extraction must actually create its record: a records-less finish would fail the
    # verifier (that case is TC-19.x's test_finish_completed_without_records_fails_verification), which
    # says nothing about params persistence.
    create = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ]
    sp.custom(_script(create, _extract()), name="intake-a15-ok")
    t_ok = _submit(operator_client, "Create a new customer Beta Heating")
    assert _approve_run(operator_client, t_ok)["status"] == "SUCCEEDED"
    params = sqlx("owner")("SELECT params FROM tasks WHERE id = %s", [str(t_ok)])[0]["params"]
    if isinstance(params, str):
        params = json.loads(params)
    assert params["scope"] == "customer" and params["customer"]["name"] == "Beta Heating", params


@pytest.mark.tc("TC-A.16")
def test_ambiguous_customer_blocks_then_email_disambiguates(operator_client: httpx.Client, sqlx, sp, mock_api):
    """Two seeded customers share the name "Gamma Painting": the name-only lookup fails the task
    AMBIGUOUS_CUSTOMER with nothing created; the same run with the gamma1 email resolves to exactly the
    one existing customer and creates nothing new."""
    amb = _script(
        [{"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
         {"emit": {"type": "finish", "outcome": "completed", "summary": "Found the customer."}}],
        _extract(customer={"name": "Gamma Painting"}),
    )
    sp.custom(amb, name="intake-a16-amb")
    before = mock_api.counts()
    t1 = _submit(operator_client, "Create a job for Gamma Painting")
    done1 = _wait_status(operator_client, t1, {"FAILED"})
    assert done1["failure_reason"] == "AMBIGUOUS_CUSTOMER", done1
    state = _plan_state(sqlx, t1)
    assert state["find_customer"] == {"count": 2, "customer_id": None}, state
    fc = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'system.find_customer'", [str(t1)]
    )
    assert fc, "no system.find_customer audit row"
    assert mock_api.counts() == before, (before, mock_api.counts())

    dis = _script(
        [{"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
         {"emit": {"type": "finish", "outcome": "completed", "summary": "Reviewed the existing customer."}}],
        _extract(customer={"name": "Gamma Painting", "email": "gamma1@gamma-painting.example.test"}),
    )
    sp.custom(dis, name="intake-a16-dis")
    t2 = _submit(operator_client, "Create a job for Gamma Painting, gamma1@gamma-painting.example.test")
    done2 = _approve_run(operator_client, t2)
    assert done2["status"] == "SUCCEEDED", done2
    state2 = _plan_state(sqlx, t2)
    assert state2["find_customer"]["count"] == 1 and state2["find_customer"]["customer_id"] == "4", state2
    assert mock_api.counts() == before, (before, mock_api.counts())


@pytest.mark.tc("TC-A.24")
def test_customer_scope_never_creates_job_or_invoice(operator_client: httpx.Client, sqlx, sp, mock_api):
    """A customer-scope task whose model reaches for a job form is rejected before execution: the params
    carry no job/invoice, and the mock shows only the one customer created. A job-less invoice
    extraction cannot even be accepted as params."""
    sp.use("cust")
    before = mock_api.counts()
    t = _submit(operator_client, "Create a new customer Beta Heating")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    params = sqlx("owner")("SELECT params FROM tasks WHERE id = %s", [str(t)])[0]["params"]
    if isinstance(params, str):
        params = json.loads(params)
    assert params["scope"] == "customer" and "job" not in params and "invoice" not in params, params
    after = mock_api.counts()
    assert after["customers"] == before["customers"] + 1
    assert after["jobs"] == before["jobs"], (before, after)
    assert after["invoices_by_status"] == before["invoices_by_status"], (before, after)

    bad = _script(
        [],
        _extract("invoice", job=None, invoice={"amount": "450.00", "currency": "USD"}),
    )
    sp.custom(bad, name="intake-a24-bad")
    t2 = _submit(operator_client, "Invoice Beta Heating 450.00 USD")
    done2 = _wait_status(operator_client, t2, {"FAILED"})
    assert done2["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", done2


@pytest.mark.tc("TC-A.29")
def test_second_create_inside_one_task_is_policy_rejected(operator_client: httpx.Client, sqlx, sp, mock_api):
    """The task creates Beta Heating once (approved, executed) and then proposes the identical create a
    second time: the policy refuses it as already-created-by-this-task, nothing dispatches, the mock
    shows exactly one new customer and the DB exactly one approval row."""
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "first create"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "duplicate create"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created Beta Heating once."}},
    ]
    sp.custom(_script(steps, _extract()), name="intake-a29")
    before = mock_api.counts()
    t = _submit(operator_client, "Create a new customer Beta Heating")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    invalid = sqlx("owner")(
        "SELECT validation_errors, execution_result FROM task_steps "
        "WHERE task_id = %s AND validation_result = 'invalid'",
        [str(t)],
    )
    assert len(invalid) == 1, invalid
    errs = invalid[0]["validation_errors"]
    errs = json.loads(errs) if isinstance(errs, str) else errs
    assert errs[0]["code"] == "policy_rejected" and "already created" in errs[0]["message"], errs
    assert invalid[0]["execution_result"] is None, invalid
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert appr == 1, appr
    after = mock_api.counts()
    assert after["customers"] == before["customers"] + 1, (before, after)


@pytest.mark.tc("TC-A.18")
def test_idempotent_replay_and_one_active_per_profile_fifo(operator_client: httpx.Client, sqlx, sp, mock_api):
    """Keyed submissions: a replay with the same key AND body returns the same task (200,
    Idempotent-Replay) without a new row; the same key with a different body is refused; while task one
    owns the profile slot task two waits PENDING, and it only starts after task one finished."""
    sp.use("cust")
    key = "a18-key-001"
    body = {"instruction": "Create a new customer Beta Heating", "target_profile": PROFILE}
    t1 = _submit(operator_client, body["instruction"], key=key)
    t2 = _submit(operator_client, "Create a new customer Beta Cooling", key="a18-key-002")

    rep = operator_client.post("/api/tasks", json=body, headers={
        "X-CSRF-Token": operator_client.csrf_token,  # type: ignore[attr-defined]
        "Idempotency-Key": key,
    })
    assert rep.status_code == 200, rep.text
    assert rep.headers.get("idempotent-replay") == "true", dict(rep.headers)
    assert rep.json()["id"] == str(t1), rep.json()
    mismatch = operator_client.post(
        "/api/tasks",
        json={"instruction": "different body entirely", "target_profile": PROFILE},
        headers={"X-CSRF-Token": operator_client.csrf_token, "Idempotency-Key": key},  # type: ignore[attr-defined]
    )
    assert mismatch.status_code == 422, mismatch.text
    assert sqlx("owner")("SELECT count(*) AS n FROM tasks")[0]["n"] == 2

    # queueing proof must happen WHILE task one holds the slot: once t1 is terminal t2 may legitimately
    # be RUNNING again, so polling for it after done1 would race the scheduler (TC-A.18's real ordering
    # guarantee is the DB-side s2 >= f1 check below).
    _wait_status(operator_client, t1, {"RUNNING", "AWAITING_APPROVAL"})
    assert _get(operator_client, t2)["status"] == "PENDING", "task two advanced while task one held the profile slot"

    done1 = _approve_run(operator_client, t1)
    assert done1["status"] == "SUCCEEDED", done1
    done2 = _approve_run(operator_client, t2)
    assert done2["status"] == "SUCCEEDED", done2
    row = sqlx("owner")(
        "SELECT (SELECT finished_at FROM tasks WHERE id = %s) AS f1, "
        "(SELECT started_at FROM tasks WHERE id = %s) AS s2",
        [str(t1), str(t2)],
    )[0]
    assert row["f1"] is not None and row["s2"] is not None and row["s2"] >= row["f1"], row
    dup = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'task.duplicate_suppressed'",
        [str(t1)],
    )[0]["n"]
    assert dup == 1, dup


@pytest.mark.tc("TC-18.9")
def test_invoice_number_is_deterministic_across_mock_resets(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    """The created invoice's number is the same value after a full reset: seq-backed numbers are part of
    the deterministic fixture, not an ever-advancing counter -- the tracer depends on it."""
    sp.use("new")
    t1 = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    assert _approve_run(operator_client, t1)["status"] == "SUCCEEDED"
    n1 = mock_ro("SELECT invoice_number FROM verify.invoices ORDER BY id DESC LIMIT 1")[0]["invoice_number"]
    assert n1 == "INV-00002", n1
    c1 = mock_api.counts()

    mock_api.reset()
    # the reset restores the mock's id sequence too, so t2 RE-creates records with the same ids; t1's
    # attributions must go first -- task_records_record_uq pins each mock record to one task forever.
    # task_records is insert-only by guard trigger, so this follows the BASE fixture's own per-test
    # state-reset dance (plugins/base.py _RESET_STATEMENTS): disable guard, delete, re-enable ALWAYS.
    sqlx("owner")("ALTER TABLE task_records DISABLE TRIGGER USER")
    sqlx("owner")("DELETE FROM task_records WHERE task_id = %s", [str(t1)])
    sqlx("owner")("ALTER TABLE task_records ENABLE ALWAYS TRIGGER task_records_guard_trg")
    sqlx("owner")("ALTER TABLE task_records ENABLE ALWAYS TRIGGER task_records_no_truncate_trg")
    t2 = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    assert _approve_run(operator_client, t2)["status"] == "SUCCEEDED"
    n2 = mock_ro("SELECT invoice_number FROM verify.invoices ORDER BY id DESC LIMIT 1")[0]["invoice_number"]
    assert n2 == n1, (n1, n2)
    assert mock_api.counts() == c1, (c1, mock_api.counts())


@pytest.mark.tc("TC-19.2")
def test_steps_pagination_walks_the_whole_run_gap_free(operator_client: httpx.Client, sqlx, sp, mock_api):
    """Polling GET /steps with after_seq=last_seq during a live NEW run yields every step exactly once:
    no gaps, no duplicates, ``last_seq`` monotonic, and the union equals the final task_steps set."""
    sp.use("new")
    t = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    seen: list[int] = []
    curs = 0
    last_seq_seen = -1
    status: dict[str, Any] = {}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        page = operator_client.get(f"/api/tasks/{t}/steps", params={"after_seq": curs, "limit": 3}).json()
        for item in page["items"]:
            seen.append(item["seq"])
        if page["items"]:
            assert page["last_seq"] > last_seq_seen, (last_seq_seen, page)
            last_seq_seen = page["last_seq"]
            curs = page["last_seq"]
        status = _get(operator_client, t)
        if status["status"] == "AWAITING_APPROVAL":
            items = operator_client.get("/api/approvals", params={"task_id": str(t)}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, "AWAITING_APPROVAL with no pending approval row"
            a = pend[0]
            r = operator_client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers={"X-CSRF-Token": operator_client.csrf_token},  # type: ignore[attr-defined]
            )
            assert r.status_code == 200, r.text
        if status["status"] in TERMINAL:
            break
        time.sleep(0.25)
    assert status.get("status") == "SUCCEEDED", status
    while True:
        page = operator_client.get(f"/api/tasks/{t}/steps", params={"after_seq": curs, "limit": 3}).json()
        if not page["items"]:
            break
        seen.extend(item["seq"] for item in page["items"])
        curs = page["last_seq"]
    db_seqs = [r["seq"] for r in sqlx("owner")(
        "SELECT seq FROM task_steps WHERE task_id = %s ORDER BY seq", [str(t)]
    )]
    assert len(seen) == len(set(seen)), seen
    assert sorted(seen) == db_seqs and db_seqs == list(range(1, len(db_seqs) + 1)), (seen, db_seqs)
