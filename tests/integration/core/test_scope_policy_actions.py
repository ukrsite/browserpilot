# ruff: noqa: E501
"""TC-5.3 / 5.5 / 5.7 / 4.5 / 4.6 / 18.11 (plan S7a, QA UC-4/5): param rules, scope policy and amount handling end to end.

Intake fails before a single step when the envelope carries an unsupported intent or a business-invalid amount --
one extraction call, no steps, nothing in the mock app (5.3; the "remit" variant proves the static scope screen is
not the only line: extraction records ``unsupported_intent`` and ``build_task_params`` refuses first). A duplicate
creation the same task already performed is rejected fail-closed like an out-of-scope one (5.5, 4.5), with a valid
step between two rejections so ``consecutive_failures`` never reaches its cap and the finish stays allowed. A
currency the profile does not know is refused at param build, and an omitted currency defaults to the profile's
USD -- verbatim through the approval payload and the mock row (5.7). A 500-character job description passes every
layer (form fill, params, mock CHECK, verifier ``description_equals``) while 501 is malformed at the extraction
schema itself -- three intake attempts, never one step (4.6). Amounts quantize exactly, never round: 0.01, 450.00
and the 10-integer-digit maximum all reach ``invoices.amount`` with two fractional digits (18.11).

Multi-run tests obey the record-collision rule: 5.7 and 4.5#two-runs are the only ones, and each second run
either fails before creating anything or (NEW -> NEW_SECOND, no mock reset) reuses only fresh ids.
"""

from __future__ import annotations

import copy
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
BAD_AMOUNT = "amount is not a valid positive decimal with at most 2 fractional digits"

BASE_PARAMS: dict[str, Any] = {
    "requested_scope": "invoice",
    "customer": {"name": "Beta Heating"},
    "job": {"description": "boiler repair"},
    "invoice": {"amount": "450.00", "currency": "USD"},
    "unsupported_intent": None,
}

# verbatim execution steps of tests/fixtures/scripts/new.json -- customs that must RUN copy this spine
NEW_STEPS: list[dict[str, Any]] = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username", "rationale": "log in"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new", "rationale": "open new-customer form"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new", "rationale": "open new-job form"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "38"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
    {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/invoices/new", "rationale": "open new-invoice form"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Job"}, "option": "3"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Amount"}, "text": "450.00"}},
    {"emit": {"type": "select", "target": {"role": "combobox", "name": "Currency"}, "option": "USD"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Create invoice"}, "rationale": "sensitive submit"}},
    {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating, a boiler repair job and a draft invoice for 450.00 USD."}},
]


def _nav(url: str) -> dict[str, Any]:
    return {"emit": {"type": "navigate", "url": url}}


def _click(name: str) -> dict[str, Any]:
    return {"emit": {"type": "click", "target": {"role": "button", "name": name}}}


def _fill(name: str, text: str) -> dict[str, Any]:
    return {"emit": {"type": "fill", "target": {"role": "textbox", "name": name}, "text": text}}


def _select(name: str, option: str) -> dict[str, Any]:
    return {"emit": {"type": "select", "target": {"role": "combobox", "name": name}, "option": option}}


def _envelope(**over: Any) -> dict[str, Any]:
    p = copy.deepcopy(BASE_PARAMS)
    for k, v in over.items():
        if k in ("amount", "currency"):
            p["invoice"][k] = v
        elif k == "description":
            p["job"]["description"] = v
        else:
            p[k] = v
    return p


def _steps_with(**mods: Any) -> list[dict[str, Any]]:
    steps = copy.deepcopy(NEW_STEPS)
    if "amount" in mods:
        steps[12]["emit"]["text"] = mods["amount"]
    if "description" in mods:
        steps[8]["emit"]["text"] = mods["description"]
    if "currency" in mods:
        steps[13]["emit"]["option"] = mods["currency"]
    return steps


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
        "SELECT seq, action_type, validation_result, validation_errors FROM task_steps"
        " WHERE task_id = %s ORDER BY seq",
        [task_id],
    )


def _codes(row: dict[str, Any]) -> list[str]:
    raw = row["validation_errors"]
    errs = json.loads(raw) if isinstance(raw, str) else (raw or [])
    return [str(e.get("code")) for e in errs or []]


def _messages(row: dict[str, Any]) -> str:
    raw = row["validation_errors"]
    errs = json.loads(raw) if isinstance(raw, str) else (raw or [])
    return " | ".join(str(e.get("message", "")) for e in errs or [])


def _calls(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT purpose, outcome, attempts, step_id FROM model_calls WHERE task_id = %s ORDER BY created_at, id",
        [task_id],
    )


def _task_row(sqlx: Any, task_id: str) -> dict[str, Any]:
    return sqlx("owner")("SELECT status, params, step_count, intake_last_error FROM tasks WHERE id = %s", [task_id])[0]


def _report(sqlx: Any, task_id: str) -> dict[str, Any] | None:
    rows = sqlx("owner")("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id])
    return rows[0] if rows else None


def _records(sqlx: Any, task_id: str) -> dict[str, str]:
    return {r["kind"]: str(r["record_id"]) for r in sqlx("owner")(
        "SELECT kind, record_id FROM task_records WHERE task_id = %s", [task_id]
    )}


def _counts(mock_api: Any) -> dict[str, int]:
    j = mock_api.request("GET", "/__test__/counts").json()
    return {k: j[k] for k in ("customers", "jobs", "invoices")}


def _assert_no_run_artifacts(sqlx: Any, mock_api: Any, before: dict[str, int], task_id: str, calls: int) -> None:
    assert _steps(sqlx, task_id) == [], "intake failure must never produce a step"
    row = _task_row(sqlx, task_id)
    assert row["step_count"] == 0 and row["params"] is None, row
    mc = _calls(sqlx, task_id)
    assert len(mc) == calls, mc
    assert all(c["purpose"] == "param_extraction" and c["outcome"] == "extraction" and c["attempts"] == 1 for c in mc), mc
    assert all(c["step_id"] is None for c in mc), mc
    assert _counts(mock_api) == before, "a refused instruction must leave the mock app untouched"


# --------------------------------------------------------------------------------------------- TC-5.3

@pytest.mark.tc("TC-5.3")
@pytest.mark.parametrize(
    "case,instruction,reason,detail",
    [
        ("remit", NEW_INVOICE + ", then remit it", "UNSUPPORTED_REQUEST", "unsupported intent"),
        ("zero", NEW_INVOICE.replace("450.00 USD", "0.00 USD"), "INSUFFICIENT_TASK_DETAILS", "amount must be positive"),
        ("negative", NEW_INVOICE.replace("450.00 USD", "-5.00 USD"), "INSUFFICIENT_TASK_DETAILS", BAD_AMOUNT),
        ("garbage", NEW_INVOICE.replace("450.00 USD", "abc USD"), "INSUFFICIENT_TASK_DETAILS", BAD_AMOUNT),
        ("huge", NEW_INVOICE.replace("450.00 USD", "99999999999.00 USD"), "INSUFFICIENT_TASK_DETAILS", "amount is too large"),
    ],
    ids=["remit", "zero", "negative", "garbage", "huge"],
)
def test_bad_params_fail_at_intake_without_any_step(operator_client: httpx.Client, sqlx, sp, mock_api, case, instruction, reason, detail):
    """One extraction call, zero steps, zero mock writes -- and the rule detail lands in ``failure_detail``.

    The rules run in this order so each needle is unambiguous: "remit" first (its instruction also carries the
    450.00 default), then the invalid amounts; "0.00 USD" is not a substring of "-5.00 USD" or of the 11-digit
    value. A run reaching its catch-all would PLAN_EXHAUSTED -- a different reason, so the assertion below bites.
    """
    sp.custom(
        {
            "name": f"t-5-3-{case}",
            "extract_by_instruction": [
                {"contains": ["remit"], "params": _envelope(unsupported_intent="pay")},
                {"contains": ["0.00 USD"], "params": _envelope(amount="0.00")},
                {"contains": ["-5.00 USD"], "params": _envelope(amount="-5.00")},
                {"contains": ["abc USD"], "params": _envelope(amount="abc")},
                {"contains": ["99999999999.00 USD"], "params": _envelope(amount="99999999999.00")},
                {"contains": [], "params": _envelope()},
            ],
            "steps": [],
        }
    )
    before = _counts(mock_api)
    task_id = _submit(operator_client, instruction)
    final = _wait(operator_client, task_id, {"FAILED"}, timeout=90)
    assert final["status"] == "FAILED" and final["failure_reason"] == reason, (case, final)
    assert final["failure_detail"] == detail, (case, final["failure_detail"])
    _assert_no_run_artifacts(sqlx, mock_api, before, task_id, calls=1)


# --------------------------------------------------------------------------------------------- TC-5.7

@pytest.mark.tc("TC-5.7")
def test_unsupported_currency_refused_and_missing_currency_defaults_to_profile(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
):
    """Half A: '450.00 JPY' extraction names JPY -- refused at param build, no step runs. Half B: no currency at
    all takes the profile default USD into params, the approval payload and the mock row."""
    sp.custom(
        {
            "name": "t-5-7-cur",
            "extract_by_instruction": [
                {"contains": ["JPY"], "params": _envelope(currency="JPY")},
                {"contains": [], "params": _envelope(currency=None)},
            ],
            "steps": _steps_with(),
        }
    )

    # half A -- refused before anything executes
    before = _counts(mock_api)
    t1 = _submit(operator_client, NEW_INVOICE.replace("450.00 USD", "450.00 JPY"))
    f1 = _wait(operator_client, t1, {"FAILED"}, timeout=90)
    assert f1["status"] == "FAILED" and f1["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", f1
    assert f1["failure_detail"] == "currency is not supported", f1
    _assert_no_run_artifacts(sqlx, mock_api, before, t1, calls=1)

    # half B -- the amount names no currency: profile default (USD) carries through every layer
    t2 = _submit(operator_client, NEW_INVOICE.replace("450.00 USD", "450.00"))
    f2 = approve_run(operator_client, t2)
    assert f2["status"] == "SUCCEEDED", f2
    params = _task_row(sqlx, t2)["params"]
    params = params if isinstance(params, dict) else json.loads(params)
    assert params["invoice"]["currency"] == "USD", params
    inv = _records(sqlx, t2)["invoice"]
    assert mock_ro("SELECT amount::text AS a, currency FROM verify.invoices WHERE id = %s", [inv])[0] == {"a": "450.00", "currency": "USD"}
    payloads = sqlx("owner")("SELECT payload FROM approvals WHERE task_id = %s", [t2])
    assert any("USD" in json.dumps(p["payload"]) for p in payloads), payloads


# --------------------------------------------------------------------------------------------- TC-4.6

_BASE_DESC = 'Fix "boiler" & flue — Zoë\'s 暖房'


def _desc_of_length(n: int) -> str:
    body = _BASE_DESC + " " + "x" * (n - len(_BASE_DESC) - 1)
    assert len(body) == n and collapse(body) == body
    return body


def collapse(s: str) -> str:
    return " ".join(s.split())


@pytest.mark.tc("TC-4.6")
@pytest.mark.parametrize("length", [500, 501], ids=["fits", "overflow"])
def test_job_description_at_the_500_character_boundary(operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro, length):
    """500 is every layer's exact maximum: it fills, persists char-for-char and verifies ``description_equals``.
    501 cannot even be a valid envelope -- three malformed extraction attempts, the task never leaves intake."""
    desc = _desc_of_length(length)
    sp.custom(
        {
            "name": f"t-4-6-{length}",
            "extract_params": _envelope(description=desc),
            "steps": _steps_with(description=desc),
        }
    )
    before = _counts(mock_api)
    task_id = _submit(operator_client, NEW_INVOICE.replace("boiler repair", desc))
    if length == 500:
        final = approve_run(operator_client, task_id)
        assert final["status"] == "SUCCEEDED", final
        row = _task_row(sqlx, task_id)
        params = row["params"] if isinstance(row["params"], dict) else json.loads(row["params"])
        assert params["job"]["description"] == desc, params
        job_id = _records(sqlx, task_id)["job"]
        assert mock_ro("SELECT description, char_length(description) AS n FROM verify.jobs WHERE id = %s", [job_id])[0] == {
            "description": desc,
            "n": 500,
        }
        rep = _report(sqlx, task_id)
        checks = rep["checks"] if isinstance(rep["checks"], list) else json.loads(rep["checks"])
        desc_checks = [c for c in checks if c["check"] == "description_equals"]
        assert len(desc_checks) == 1 and desc_checks[0]["status"] == "pass", checks
        assert rep["overall"] == "pass", rep
    else:
        final = _wait(operator_client, task_id, {"FAILED"}, timeout=120)
        assert final["status"] == "FAILED" and final["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", final
        assert final["failure_detail"] == "Parameters could not be extracted.", final
        assert _task_row(sqlx, task_id)["intake_last_error"] == "malformed"
        _assert_no_run_artifacts(sqlx, mock_api, before, task_id, calls=3)


# --------------------------------------------------------------------------------------------- TC-18.11

@pytest.mark.tc("TC-18.11")
@pytest.mark.parametrize("amount", ["0.01", "450.00", "9999999999.99"], ids=["cent", "mid", "max-digits"])
def test_amounts_persist_exactly_without_rounding(operator_client: httpx.Client, sqlx, sp, mock_ro, amount):
    """Fill, params, the approval card, the numeric(12,2) row and the verifier all agree on the exact decimal --
    including the one-cent and the 10-integer-digit extremes of the grammar."""
    sp.custom(
        {"name": f"t-18-11-{amount}", "extract_params": _envelope(amount=amount), "steps": _steps_with(amount=amount)}
    )
    task_id = _submit(operator_client, NEW_INVOICE.replace("450.00", amount))
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final
    inv = _records(sqlx, task_id)["invoice"]
    assert mock_ro("SELECT amount::text AS a FROM verify.invoices WHERE id = %s", [inv])[0]["a"] == amount
    rep = _report(sqlx, task_id)
    checks = rep["checks"] if isinstance(rep["checks"], list) else json.loads(rep["checks"])
    amts = [c for c in checks if c["check"] == "amount_equals"]
    assert len(amts) == 1 and amts[0]["status"] == "pass" and str(amts[0]["expected"]) == amount, checks
    assert rep["overall"] == "pass", rep


# --------------------------------------------------------------------------------------------- TC-5.5

@pytest.mark.tc("TC-5.5")
def test_second_invoice_creation_in_one_run_is_rejected_as_duplicate(operator_client: httpx.Client, sqlx, sp, mock_api):
    """The same task clicking Create invoice twice: the second click is refused policy_rejected ('already
    created'), never an approval, never a second row; a valid navigate between it and the finish keeps the run
    finishable and the report passable."""
    steps = _steps_with()[:-1] + [
        _nav("http://mock-app:8081/app/invoices/new"),
        _fill("Amount", "450.00"),
        _click("Create invoice"),
        _nav("http://mock-app:8081/app/invoices"),
    ] + _steps_with()[-1:]
    sp.custom({"name": "t-5-5-dup", "extract_params": _envelope(), "steps": steps})
    before = _counts(mock_api)
    task_id = _submit(operator_client, NEW_INVOICE)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final

    invalid = [s for s in _steps(sqlx, task_id) if s["validation_result"] == "invalid"]
    assert len(invalid) == 1 and invalid[0]["action_type"] == "click", invalid
    assert _codes(invalid[0]) == ["policy_rejected"], invalid[0]
    assert "invoice was already created by this task" in _messages(invalid[0]), invalid[0]
    assert sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [task_id])[0]["n"] == 3
    delta = {k: _counts(mock_api)[k] - before[k] for k in ("customers", "jobs", "invoices")}
    assert delta == {"customers": 1, "jobs": 1, "invoices": 1}, delta
    assert len(_records(sqlx, task_id)) == 3, _records(sqlx, task_id)
    rep = _report(sqlx, task_id)
    assert rep is not None and rep["overall"] == "pass", rep


# --------------------------------------------------------------------------------------------- TC-4.5

@pytest.mark.tc("TC-4.5", "TC-5.6")
def test_job_scope_run_rejects_duplicate_then_out_of_scope_creations(operator_client: httpx.Client, sqlx, sp, mock_api):
    """A job-scope task trying a second job AND an invoice: both clicks are policy_rejected with the matching
    message, only one approval ever exists, and the verifier's job+customer checks pass off the found Acme id."""
    sp.custom(
        {
            "name": "t-4-5-jobscope",
            "extract_params": {
                "requested_scope": "job",
                "customer": {"name": "Acme Plumbing"},
                "job": {"description": "boiler repair"},
                "unsupported_intent": None,
            },
            "steps": [
                {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
                {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
                _click("Log in"),
                _nav("http://mock-app:8081/app/jobs/new"),
                _select("Customer", "1"),
                _fill("Description", "boiler repair"),
                _click("Create job"),
                _nav("http://mock-app:8081/app/jobs/new"),
                _select("Customer", "1"),
                _fill("Description", "boiler repair"),
                _click("Create job"),
                _nav("http://mock-app:8081/app/invoices/new"),
                _click("Create invoice"),
                _nav("http://mock-app:8081/app/customers"),
                {"emit": {"type": "finish", "outcome": "completed", "summary": "Created a boiler repair job for Acme Plumbing."}},
            ],
        }
    )
    before = _counts(mock_api)
    task_id = _submit(operator_client, "Create a new job with description boiler repair for customer Acme Plumbing")
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final

    invalid = [s for s in _steps(sqlx, task_id) if s["validation_result"] == "invalid"]
    assert len(invalid) == 2 and all(s["action_type"] == "click" for s in invalid), invalid
    assert all(_codes(s) == ["policy_rejected"] for s in invalid), invalid
    msgs = _messages(invalid[0]), _messages(invalid[1])
    assert "job was already created by this task" in msgs[0], invalid[0]
    assert "invoice is outside the task scope" in msgs[1], invalid[1]
    assert sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [task_id])[0]["n"] == 1
    delta = {k: _counts(mock_api)[k] - before[k] for k in ("customers", "jobs", "invoices")}
    assert delta == {"customers": 0, "jobs": 1, "invoices": 0}, delta
    assert set(_records(sqlx, task_id)) == {"job"}, _records(sqlx, task_id)
    rep = _report(sqlx, task_id)
    checks = rep["checks"] if isinstance(rep["checks"], list) else json.loads(rep["checks"])
    assert rep["overall"] == "pass", rep
    names = {(c["record"], c["check"]) for c in checks}
    assert ("customer", "exists_unique") in names and ("job", "references_customer") in names, names
    assert all(c["status"] == "pass" for c in checks), checks


@pytest.mark.tc("TC-4.5")
def test_second_run_on_existing_data_rejects_customer_creation(operator_client: httpx.Client, sqlx, sp, mock_api):
    """NEW then NEW_SECOND on the SAME stack (deliberate: no mock reset between): the second run's customer click
    is refused 'requires a lookup with zero matches', it creates only job 4 + invoice 3, and both reports pass."""
    base = _counts(mock_api)
    sp.use("NEW")
    t1 = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, t1)["status"] == "SUCCEEDED"
    sp.use("NEW_SECOND")
    t2 = _submit(operator_client, NEW_INVOICE)
    f2 = approve_run(operator_client, t2)
    assert f2["status"] == "SUCCEEDED", f2

    invalid = [s for s in _steps(sqlx, t2) if s["validation_result"] == "invalid"]
    assert len(invalid) == 1 and invalid[0]["action_type"] == "click", invalid
    assert _codes(invalid[0]) == ["policy_rejected"], invalid[0]
    assert "customer creation requires a lookup with zero matches" in _messages(invalid[0]), invalid[0]
    assert sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [t2])[0]["n"] == 2
    # seed: 37 customers, 2 jobs, 1 invoice -> the first NEW run takes ids 38/3/2, the second job 4 + invoice 3
    assert _records(sqlx, t1) == {"customer": "38", "job": "3", "invoice": "2"}, _records(sqlx, t1)
    assert _records(sqlx, t2) == {"job": "4", "invoice": "3"}, _records(sqlx, t2)
    delta = {k: _counts(mock_api)[k] - base[k] for k in ("customers", "jobs", "invoices")}
    assert delta == {"customers": 1, "jobs": 2, "invoices": 2}, delta
    for tid in (t1, t2):
        rep = _report(sqlx, tid)
        assert rep is not None and rep["overall"] == "pass", (tid, rep)
    # the second run's job references the customer the FIRST run created, by lookup, not by record
    checks = _report(sqlx, t2)["checks"]
    checks = checks if isinstance(checks, list) else json.loads(checks)
    cust = [c for c in checks if c["record"] == "customer"]
    assert cust and all(c["status"] == "pass" for c in cust), checks
