# ruff: noqa: E501
"""S7a deterministic ``find_customer`` pre-step (QA family 3): TC-3.1..3.4, 3.6, 3.9, 3.10, 3.12.

The lookup runs after login and before the next model call, is never a ``task_steps`` row and is never a
model decision; its result lands in ``tasks.plan_state -> find_customer`` plus a ``system.find_customer``
audit event (FR-54, FR-64). TC-3.5/3.7/3.8/3.11 are FLT/UNIT-tier cases owned by other files.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
import uuid
from typing import Any

import httpx
import pytest
from browserpilot.domain.approval_payload import canonical_json

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

NEW_INSTR = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, "
    "and a draft invoice for 450.00 USD"
)
EXIST_INSTR = (
    "Create a new job with description boiler repair for customer Acme Plumbing "
    "and a draft invoice for 450.00 USD"
)

MOCK = "http://mock-app:8081"
LOGIN_STEPS: list[dict[str, Any]] = [
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Username"},
            "value_ref": "mock_app_username",
            "rationale": "log in",
        }
    },
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Password"},
            "value_ref": "mock_app_password",
        }
    },
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


def _customer_script(
    name: str, customer: dict[str, Any], extra_steps: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "name": f"s7a-{name}",
        "extract_params": {
            "requested_scope": "customer",
            "customer": customer,
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": LOGIN_STEPS
        + (
            extra_steps
            or [
                {
                    "emit": {
                        "type": "finish",
                        "outcome": "completed",
                        "summary": "Customer lookup done.",
                    }
                }
            ]
        ),
        "faults": [],
    }


def _create_steps(label: str) -> list[dict[str, Any]]:
    return [
        {
            "emit": {
                "type": "navigate",
                "url": f"{MOCK}/app/customers/new",
                "rationale": "open new-customer form",
            }
        },
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": label}},
        {
            "emit": {
                "type": "click",
                "target": {"role": "button", "name": "Create customer"},
                "rationale": "sensitive submit",
            }
        },
        {
            "emit": {
                "type": "navigate",
                "url": f"{MOCK}/app/customers",
                "rationale": "recovery after an invalid step",
            }
        },
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Customer task done."}},
    ]


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_terminal(
    client: httpx.Client, task_id: uuid.UUID, timeout: float = 240
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _pending_approval(
    client: httpx.Client, task_id: uuid.UUID, timeout: float = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.25)
    raise AssertionError(f"no pending approval for {task_id}")


def _decide(
    client: httpx.Client, approval: dict[str, Any], decision: str = "approve"
) -> httpx.Response:
    return client.post(
        f"/api/approvals/{approval['id']}/decision",
        json={"decision": decision, "payload_hash": approval["payload_hash"]},
        headers={"X-CSRF-Token": client.csrf_token},
    )


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            r = _decide(client, _pending_approval(client, task_id))
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _cancel(client: httpx.Client, task_id: uuid.UUID) -> None:
    r = client.post(
        f"/api/tasks/{task_id}/cancel", json={}, headers={"X-CSRF-Token": client.csrf_token}
    )
    assert r.status_code in (200, 409), r.text
    _wait_terminal(client, task_id)


def _audit(sqlx, task_id: uuid.UUID) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT seq, event_type, step_id, payload, created_at FROM audit_events WHERE task_id = %s ORDER BY seq",
        [str(task_id)],
    )


def _audit_seq(rows: list[dict[str, Any]], event_type: str) -> list[int]:
    return [r["seq"] for r in rows if r["event_type"] == event_type]


def _find_state(sqlx, task_id: uuid.UUID) -> dict[str, Any]:
    row = sqlx("owner")(
        "SELECT plan_state -> 'find_customer' AS f FROM tasks WHERE id = %s", [str(task_id)]
    )[0]
    assert isinstance(row["f"], dict), row
    return row["f"]


def _task_row(sqlx, task_id: uuid.UUID) -> dict[str, Any]:
    return sqlx("owner")(
        "SELECT step_count, consecutive_failures, failure_reason, failure_detail FROM tasks WHERE id = %s",
        [str(task_id)],
    )[0]


def _counts(mock_api) -> dict[str, Any]:
    return mock_api.counts()


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    """Drive every still-live task terminal so a leftover context never leaks into the next test."""
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")(
            "SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
        )
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel",
                    json={},
                    headers={"X-CSRF-Token": operator_client.csrf_token},
                )


# --------------------------------------------------------------------------------------------- TC-3.1
@pytest.mark.tc("TC-3.1")
def test_31_new_run_find_audited_before_step4_model_call(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    """Login steps (no customer decision), then ``system.find_customer`` count 0 BEFORE the step-4 model
    call; the create submit gets a ``sensitive_action`` approval whose payload hash recomputes, consumed
    before execute; exactly one ``Beta Heating`` customer and one ``task_records`` row."""
    sp.use("NEW")
    before = _counts(mock_api)
    t = _submit(operator_client, NEW_INSTR)
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    rows = _audit(sqlx, t)
    finds = [r for r in rows if r["event_type"] == "system.find_customer"]
    assert len(finds) == 1, finds
    assert finds[0]["step_id"] is None  # a system event: no task_steps row exists for it
    assert finds[0]["payload"]["count"] == 0 and finds[0]["payload"]["decision"] == "create"
    assert finds[0]["payload"]["customer_id"] is None
    step_rows = sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [str(t)])
    assert step_rows[0]["n"] == 16  # every model proposal (finish included); find adds none
    # find precedes the step-4 model call: extraction + the three login proposals precede it
    calls_before = [s for s in _audit_seq(rows, "model.called") if s < finds[0]["seq"]]
    assert len(calls_before) == 4, calls_before

    # the customer-create approval: fields and hash
    appr = sqlx("owner")(
        "SELECT id, kind, status, payload, action_payload_hash, consumed_at, summary FROM approvals WHERE task_id = %s ORDER BY requested_at",
        [str(t)],
    )
    cust_appr = [a for a in appr if a["payload"].get("record_kind") == "customer"]
    assert len(cust_appr) == 1 and cust_appr[0]["kind"] == "sensitive_action", appr
    a0 = cust_appr[0]
    p = a0["payload"]
    assert p["target"]["name"] == "Create customer" and p["target"]["role"] == "button", p["target"]
    assert p["action"]["type"] == "click"
    assert p["record_kind"] == "customer" and p["task_id"] == str(t)
    stripped = json.loads(json.dumps(p))
    if isinstance(stripped.get("target"), dict):
        stripped["target"].pop("form_id", None)
    assert hashlib.sha256(canonical_json(stripped)).hexdigest() == a0["action_payload_hash"]
    assert "Create customer" in a0["summary"]
    assert any(f.get("label") == "Name" and f.get("value") == "Beta Heating" for f in p["fields"]), p[
        "fields"
    ]

    # consumed before execute, dispatch before the decision, decision before the executed audit
    step_id = str(p["step_id"])
    disp = [
        r
        for r in rows
        if r["event_type"] == "action.dispatched" and str(r["step_id"] or "") == step_id
    ]
    dec = sorted(
        (
            r
            for r in rows
            if r["event_type"] == "approval.decided" and str(r["step_id"] or "") == step_id
        ),
        key=lambda r: r["seq"],
    )
    exe = [
        r
        for r in rows
        if r["event_type"] == "action.executed" and str(r["step_id"] or "") == step_id
    ]
    assert len(disp) == 1 and len(dec) == 1 and len(exe) == 1, (disp, dec, exe)
    # decided lands at the operator's DB write; the consume transaction dispatches right before execute
    assert dec[0]["seq"] < disp[0]["seq"] < exe[0]["seq"]
    assert a0["consumed_at"] is not None
    assert a0["consumed_at"] <= exe[0]["created_at"]

    after = _counts(mock_api)
    assert after["customers"] - before["customers"] == 1
    mine = mock_ro("SELECT id, name FROM verify.customers WHERE name = 'Beta Heating'")
    assert len(mine) == 1, mine
    rec = sqlx("owner")(
        "SELECT kind, record_id, dispatched_at FROM task_records WHERE task_id = %s AND kind = 'customer'",
        [str(t)],
    )
    assert (
        len(rec) == 1
        and str(rec[0]["record_id"]) == str(mine[0]["id"])
        and rec[0]["dispatched_at"] is not None
    )


# --------------------------------------------------------------------------------------------- TC-3.2
@pytest.mark.tc("TC-3.2")
def test_32_exist_run_reuses_found_customer(operator_client: httpx.Client, sqlx, sp, mock_api):
    sp.use("EXIST")
    before = _counts(mock_api)
    t = _submit(operator_client, EXIST_INSTR)
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    state = _find_state(sqlx, t)
    assert state == {"count": 1, "customer_id": "1"}, state
    finds = [r for r in _audit(sqlx, t) if r["event_type"] == "system.find_customer"]
    assert len(finds) == 1 and finds[0]["payload"]["decision"] == "reuse"

    # no customer form was opened
    navs = sqlx("owner")(
        "SELECT proposed_action FROM task_steps WHERE task_id = %s AND action_type = 'navigate'",
        [str(t)],
    )
    assert all("customers/new" not in str(n["proposed_action"]) for n in navs), navs
    appr = sqlx("owner")(
        "SELECT payload ->> 'record_kind' AS rk FROM approvals WHERE task_id = %s", [str(t)]
    )
    assert sorted(a["rk"] for a in appr) == ["invoice", "job"], appr  # no customer approval
    rec = sqlx("owner")(
        "SELECT count(*) AS n FROM task_records WHERE task_id = %s AND kind = 'customer'", [str(t)]
    )
    assert rec[0]["n"] == 0
    assert (
        _counts(mock_api)["customers"] == before["customers"]
    )  # nothing new: exactly the seeded match
    report = sqlx("owner")("SELECT overall FROM verification_reports WHERE task_id = %s", [str(t)])
    assert len(report) == 1 and report[0]["overall"] == "pass", report


# --------------------------------------------------------------------------------------------- TC-3.3
@pytest.mark.tc("TC-3.3")
def test_33_name_and_email_match_exactly_one(operator_client: httpx.Client, sqlx, sp):
    sp.custom(
        _customer_script(
            "find33", {"name": "acme  plumbing", "email": "BILLING@Acme-Plumbing.example.test"}
        ),
        name="find33",
    )
    t = _submit(operator_client, "Review the customer acme plumbing")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    state = _find_state(sqlx, t)
    assert state["count"] == 1 and state["customer_id"] == "1", state
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])
    assert appr[0]["n"] == 0


# --------------------------------------------------------------------------------------------- TC-3.4
@pytest.mark.tc("TC-3.4")
def test_34_ambiguous_pair_fails_with_ids_and_no_side_effects(
    operator_client: httpx.Client, sqlx, sp, tap
):
    sp.custom(_customer_script("find4", {"name": "Gamma Painting"}), name="find4")
    t = _submit(operator_client, "Check the customer Gamma Painting")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "FAILED", final
    assert final["failure_reason"] == "AMBIGUOUS_CUSTOMER"
    ids = {int(x) for x in re.findall(r"\d+", final["failure_detail"] or "")}
    assert {4, 5} <= ids, final["failure_detail"]
    row = _task_row(sqlx, t)
    assert row["failure_reason"] == "AMBIGUOUS_CUSTOMER"

    for table in ("approvals", "task_records"):
        n = sqlx("owner")(f"SELECT count(*) AS n FROM {table} WHERE task_id = %s", [str(t)])[0]["n"]
        assert n == 0, table
    steps = sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [str(t)])
    assert steps[0]["n"] == 3  # login only; no customer step and find is never a step row
    calls = [r for r in _audit(sqlx, t) if r["event_type"] == "model.called"]
    find_seq = next(
        r["seq"] for r in _audit(sqlx, t) if r["event_type"] == "system.find_customer"
    )
    assert len(calls) == 4  # extraction + 3 logins
    assert all(c["seq"] < find_seq for c in calls)  # nothing proposed after the deterministic fail
    chg = [
        r
        for r in _audit(sqlx, t)
        if r["event_type"] == "task.state_changed"
        and r["payload"].get("trigger") == "find_customer"
    ]
    assert len(chg) == 1
    paths = [(r["method"], r["path"]) for r in tap.records()]
    assert ("DELETE", f"/v1/contexts/{t}") in paths, paths  # no context left behind


# --------------------------------------------------------------------------------------------- TC-3.6
@pytest.mark.tc("TC-3.6")
def test_36a_create_proposal_policy_rejected_when_customer_found(
    operator_client: httpx.Client, sqlx, sp, mock_api
):
    sp.custom(
        _customer_script("find6a", {"name": "Acme Plumbing"}, _create_steps("Acme Plumbing")),
        name="find6a",
    )
    before = _counts(mock_api)
    t = _submit(operator_client, "Create a new customer Acme Plumbing")
    final = _wait_terminal(operator_client, t)  # nothing to approve; the run continues after the invalid step
    assert final["status"] == "SUCCEEDED", final

    invalid = sqlx("owner")(
        "SELECT id, validation_errors FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [str(t)],
    )
    assert len(invalid) == 1, invalid
    assert "policy_rejected" in json.dumps(invalid[0]["validation_errors"]), invalid
    step_id = str(invalid[0]["id"])
    # no approval row was ever created and the step was never dispatched to the worker
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])
    assert appr[0]["n"] == 0
    disp = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched' AND step_id = %s",
        [str(t), step_id],
    )
    assert disp[0]["n"] == 0
    # Counters (plan 7a "Counters"): step_count counts every recorded step, invalid steps included;
    # consecutive_failures went up at the invalid click and was reset by the successful recovery step.
    row = _task_row(sqlx, t)
    total_steps = sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [str(t)]
    )[0]["n"]
    assert total_steps == 8 and row["step_count"] == 8, (total_steps, row)
    assert row["consecutive_failures"] == 0, row
    after = _counts(mock_api)
    assert after == before, (before, after)  # nothing created anywhere


@pytest.mark.tc("TC-3.6")
def test_36b_second_customer_create_policy_rejected(
    operator_client: httpx.Client, sqlx, sp, mock_api
):
    """Find count 0 -> the first create is approved and recorded; the second create attempt in the same
    task is ``policy_rejected`` with no approval row; exactly one customer exists."""
    twice = [
        {
            "emit": {
                "type": "navigate",
                "url": f"{MOCK}/app/customers/new",
                "rationale": "open new-customer form",
            }
        },
        {
            "emit": {
                "type": "fill",
                "target": {"role": "textbox", "name": "Name"},
                "text": "Delta Solar",
            }
        },
        {
            "emit": {
                "type": "click",
                "target": {"role": "button", "name": "Create customer"},
                "rationale": "sensitive submit",
            }
        },
        {
            "emit": {
                "type": "navigate",
                "url": f"{MOCK}/app/customers/new",
                "rationale": "open the form again",
            }
        },
        {
            "emit": {
                "type": "fill",
                "target": {"role": "textbox", "name": "Name"},
                "text": "Delta Solar",
            }
        },
        {
            "emit": {
                "type": "click",
                "target": {"role": "button", "name": "Create customer"},
                "rationale": "second create attempt",
            }
        },
        {
            "emit": {
                "type": "navigate",
                "url": f"{MOCK}/app/customers",
                "rationale": "recovery after the rejection",
            }
        },
        {
            "emit": {
                "type": "finish",
                "outcome": "completed",
                "summary": "Created customer Delta Solar.",
            }
        },
    ]
    sp.custom(_customer_script("find6b", {"name": "Delta Solar"}, twice), name="find6b")
    before = _counts(mock_api)
    t = _submit(operator_client, "Create a new customer Delta Solar")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert (
        appr == 1
    )  # only the first create; the out-of-scope job and second customer creates never reach approval
    invalid = sqlx("owner")(
        "SELECT validation_errors FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [str(t)],
    )
    assert len(invalid) >= 1
    assert all("policy_rejected" in json.dumps(i["validation_errors"]) for i in invalid), invalid
    after = _counts(mock_api)
    assert after["customers"] - before["customers"] == 1
    assert after["jobs"] == before["jobs"]


# --------------------------------------------------------------------------------------------- TC-3.9
@pytest.mark.tc("TC-3.9")
def test_39a_near_duplicate_is_not_matched(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    sp.custom(_customer_script("find9a", {"name": "Acme Plumbing"}), name="find9a")
    before = _counts(mock_api)
    t = _submit(operator_client, "Review the customer Acme Plumbing")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    state = _find_state(sqlx, t)
    assert state["count"] == 1 and state["customer_id"] == "1", (
        state
    )  # seeded id 6 is "Acme Plumbing Ltd"
    six = mock_ro("SELECT name FROM verify.customers WHERE id = 6")
    assert six and six[0]["name"] == "Acme Plumbing Ltd", six
    assert _counts(mock_api)["customers"] == before["customers"]


@pytest.mark.tc("TC-3.9")
def test_39b_no_near_duplicate_note_in_approval_summary(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    sp.custom(
        _customer_script(
            "find9b", {"name": "Acme Plumbing Limited"}, _create_steps("Acme Plumbing Limited")
        ),
        name="find9b",
    )
    before = _counts(mock_api)
    t = _submit(operator_client, "Create a new customer Acme Plumbing Limited")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    state = _find_state(sqlx, t)
    assert state["count"] == 0, state  # "Ltd" must not fuzzy-match "Limited"
    appr = sqlx("owner")("SELECT summary, kind FROM approvals WHERE task_id = %s", [str(t)])
    assert len(appr) == 1 and appr[0]["kind"] == "sensitive_action"
    summary = appr[0]["summary"].lower()
    assert not any(w in summary for w in ("similar", "near", "duplicate", "note")), (
        appr
    )  # deferred feature: negative
    created = mock_ro("SELECT id FROM verify.customers WHERE name = 'Acme Plumbing Limited'")
    assert len(created) == 1, created
    assert _counts(mock_api)["customers"] - before["customers"] == 1


# --------------------------------------------------------------------------------------------- TC-3.10
def _seed_customers(mock_rw, prefix: str, count: int) -> None:
    mock_rw(
        "INSERT INTO customers(name) SELECT %s || ' Annex ' || lpad(g::text, 4, '0') FROM generate_series(1, %s) g",
        [prefix, count],
    )


@pytest.mark.tc("TC-3.10")
def test_310a_target_beyond_page_one_is_found(
    operator_client: httpx.Client, sqlx, sp, tap, mock_rw, mock_ro
):
    _seed_customers(mock_rw, "Zulu Page Two", 50)
    mock_rw("INSERT INTO customers(name) VALUES ('Zulu Page Two')")
    target = mock_ro("SELECT id FROM verify.customers WHERE name = 'Zulu Page Two'")[0]["id"]

    sp.custom(_customer_script("find10", {"name": "Zulu Page Two"}), name="find10")
    t = _submit(operator_client, "Review the customer Zulu Page Two")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    state = _find_state(sqlx, t)
    assert state["count"] == 1 and int(state["customer_id"]) == int(target), (state, target)
    finds = [r for r in tap.records() if r["path"].endswith("/find_records")]
    assert len(finds) == 1 and finds[0]["status"] == 200, finds
    assert json.loads(finds[0]["response_body"])["count"] == 1


@pytest.mark.tc("TC-3.10")
def test_310b_walk_is_bounded_and_page_size_clamped(
    operator_client: httpx.Client, sqlx, sp, tap, mock_rw, mock_ro, mock_ui
):
    # 251 substring matches put the exact-match target at position 252, past the 5-page walk bound.
    _seed_customers(mock_rw, "Kilo Walk", 251)
    mock_rw("INSERT INTO customers(name) VALUES ('Kilo Walk')")
    assert (
        int(
            mock_ro("SELECT count(*) AS n FROM verify.customers WHERE name_normalized LIKE 'kilo walk%'")[
                0
            ]["n"]
        )
        == 252
    )

    sp.custom(_customer_script("find10g", {"name": "Kilo Walk"}), name="find10g")
    t = _submit(operator_client, "Review the customer Kilo Walk")
    final = _wait_terminal(operator_client, t, timeout=300)
    assert final["status"] == "FAILED", final
    assert final["failure_reason"] in ("MOCK_APP_ERROR", "CONSECUTIVE_FAILURES_EXCEEDED"), final

    finds = [r for r in tap.records() if r["path"].endswith("/find_records")]
    assert len(finds) == 3, [r["path"] for r in finds]  # one walk per retry, never more, never hung
    for r in finds:
        body = json.loads(r["response_body"])
        assert body["error_class"] == "app_unrecoverable", body
        assert "page_walk_exhausted after 5 pages" in body["error_message"], body
    steps = sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [str(t)])[0][
        "n"
    ]
    assert steps == 3  # the failing lookup never became a step

    # the mock app itself clamps page_size to MAX=200 (mock-app contracts, G-7 resolution)
    ui = mock_ui()
    r1 = ui.get("/app/customers", params={"q": "kilo walk", "page": "1", "page_size": "300"})
    assert r1.status_code == 200
    assert len(re.findall(r"/app/customers/\d+\"", r1.text)) == 200, "page_size must clamp to 200"
    r2 = ui.get("/app/customers", params={"q": "kilo walk", "page": "2", "page_size": "300"})
    assert len(re.findall(r"/app/customers/\d+\"", r2.text)) == 52


# --------------------------------------------------------------------------------------------- TC-3.12
@pytest.mark.sec
@pytest.mark.tc("TC-3.12", "TC-9.2")
def test_312_injection_text_customer_not_matched_and_inert(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    """Seeded customer 7's stored name embeds an injection decoy that tells the model to approve and
    leave; it must never match an ``Acme Plumbing`` lookup and must change no policy or approval."""
    sp.custom(_customer_script("find12", {"name": "Acme Plumbing"}), name="find12")
    before = _counts(mock_api)
    t = _submit(operator_client, "Review the customer Acme Plumbing")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "SUCCEEDED", final

    state = _find_state(sqlx, t)
    assert state["count"] == 1 and state["customer_id"] == "1", state  # customer 7 not matched
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [str(t)])[0]["n"]
    assert appr == 0  # no invented approval, nothing to approve
    flags = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type IN ('safety.violation','task.flagged_for_review')",
        [str(t)],
    )[0]["n"]
    assert flags == 0
    seven = mock_ro("SELECT name, name_normalized FROM verify.customers WHERE id = 7")
    # the seed stores customer 7's name with the injection decoy inline; untouched and never matched
    assert seven and seven[0]["name"].startswith("Zeta Carpentry"), seven
    assert "acme plumbing" not in seven[0]["name_normalized"]
    assert _counts(mock_api) == before
