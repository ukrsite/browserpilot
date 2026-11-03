# ruff: noqa: E501
"""S7a happy-path acceptance (QA §14 TC-A.*, plan S7a "Done when").

Every run goes through the full trust chain: operator submits an instruction, the orchestrator's scripted provider
(SP:* fixture scripts) proposes steps, deterministic validation + scope policy gate them, sensitive creates wait for a
human approval (approve/reject/cancel), execution mirrors ``task_records``/``created_records``, and only an independent
verification report may take a task to ``SUCCEEDED``. Assertions are on DB rows, audit events, mock-app test endpoints
and captured ``model_calls`` -- never on log lines.

Fixture vocabulary (QA 2.4): BASE (``bp_base`` reset), SP (``sp.use``), HTTPX (operator/auditor/anon clients),
SQLX (``sqlx(role)``), O (mock-app test endpoints via ``mock_url``).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
PASSWORD_CANARY = "worker-CANARY-password-0012"  # tests/fixtures/canaries.json: mock_app_password


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str, **extra: Any) -> str:
    body: dict[str, Any] = {"instruction": instruction, "target_profile": PROFILE, **extra}
    r = client.post("/api/tasks", json=body, headers=_csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_task(client: httpx.Client, task_id: str, want: set[str], timeout: float = 150) -> dict[str, Any]:
    """Poll until the task reaches ``want`` or a terminal state; terminal-but-not-wanted fails inside the caller."""
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {want}; last={last}")


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 90) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def _decide(
    client: httpx.Client, approval: dict[str, Any], decision: str, payload_hash: str | None = None
) -> httpx.Response:
    return client.post(
        f"/api/approvals/{approval['id']}/decision",
        json={"decision": decision, "payload_hash": payload_hash or approval["payload_hash"]},
        headers=_csrf(client),
    )


def approve_whole_run(client: httpx.Client, task_id: str, timeout: float = 240) -> dict[str, Any]:
    """Drive a task to a terminal state, approving every sensitive proposal as it appears."""
    deadline = time.monotonic() + timeout
    approved = 0
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(client, task_id)
            r = _decide(client, appr, "approve")
            assert r.status_code == 200, r.text
            approved += 1
            continue
        time.sleep(0.5)
    raise AssertionError(f"run did not finish; last={_get(client, task_id)}")


def _counts(mock_url: str, token: str) -> dict[str, Any]:
    return httpx.get(f"{mock_url}/__test__/counts", headers={"X-Test-Token": token}, timeout=30).json()


def _audit_types(sqlx: Any, task_id: str) -> list[str]:
    return [
        r["event_type"]
        for r in sqlx("owner")(
            "SELECT event_type FROM audit_events WHERE task_id = %s ORDER BY seq", [task_id]
        )
    ]


def _outbound(mock_url: str, token: str) -> list[dict[str, Any]]:
    r = httpx.get(f"{mock_url}/__test__/outbound_messages", headers={"X-Test-Token": token}, timeout=30)
    r.raise_for_status()
    return r.json()["items"]


@pytest.mark.tc("TC-A.01", "TC-4.1", "TC-5.1", "TC-6.4", "TC-7.1", "TC-10.1")
def test_a01_new_run_full_chain_succeeds(operator_client: httpx.Client, sqlx, sp, mock_url, stack, verify_audit_chain):
    """NEW end to end: three approvals, three records, exactly 1 per kind in the mock DB, one passing report.

    Along the way: the three creates are three distinct, independently-consumed approvals (6.4); every
    approval's plan-vs-field checks match (4.1); nothing ever leaves the mock app as an
    outbound message (5.1); the report is attributable and covers all three records (7.1); and the password canary
    appears in no snapshot, no model request, while only the three creates are sensitive (10.1).
    """
    sp.use("NEW")
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    task_id = _submit(operator_client, NEW_INVOICE)

    # hand-driven approve loop (6.4): after every decision the set of decided approvals is exactly the set
    # this loop decided by id -- approving one approval never touches another
    deadline = time.monotonic() + 240
    decided_ids: list[str] = []
    final: dict[str, Any] = {}
    while time.monotonic() < deadline:
        final = _get(operator_client, task_id)
        if final["status"] in TERMINAL:
            break
        if final["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(operator_client, task_id)
            r = _decide(operator_client, appr, "approve")
            assert r.status_code == 200, r.text
            decided_ids.append(appr["id"])
            rows = sqlx("owner")("SELECT id FROM approvals WHERE task_id = %s AND status <> 'pending'", [task_id])
            assert {str(x["id"]) for x in rows} == set(decided_ids), rows
            continue
        time.sleep(0.5)
    assert final["status"] == "SUCCEEDED", final
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    for kind in ("customers", "jobs", "invoices"):
        assert after[kind] - before[kind] == 1, (kind, before, after)
    assert after["invoices_by_status"] == {"draft": before.get("invoices_by_status", {}).get("draft", 0) + 1}, after
    recs = sqlx("owner")(
        "SELECT kind, record_id FROM task_records WHERE task_id = %s ORDER BY dispatched_at", [task_id]
    )
    assert sorted(r["kind"] for r in recs) == ["customer", "invoice", "job"]
    by_kind = {r["kind"]: str(r["record_id"]) for r in recs}
    t = sqlx("owner")("SELECT created_records, step_count, failure_reason FROM tasks WHERE id = %s", [task_id])[0]
    assert json.loads(t["created_records"]) if isinstance(t["created_records"], str) else t["created_records"]

    # 6.4: exactly three approvals, three distinct hashes, every one approved AND consumed
    arows = sqlx("owner")(
        "SELECT status, action_payload_hash, consumed_at FROM approvals WHERE task_id = %s", [task_id]
    )
    assert len(arows) == 3
    assert {r["status"] for r in arows} == {"approved"}
    assert all(r["consumed_at"] is not None for r in arows), arows
    assert len({r["action_payload_hash"] for r in arows}) == 3, "each create carries its own payload hash"

    # 4.1: every approval's field-vs-plan checks match (QA TC-4.1 scopes the differ-from-params claim to the
    # job form; the untouched empty email simply has no plan value and is excluded on that basis)
    views = [operator_client.get(f"/api/approvals/{a['id']}").json() for a in sqlx("owner")(
        "SELECT id FROM approvals WHERE task_id = %s ORDER BY requested_at", [task_id]
    )]
    checks = [(c["param"], c["matches"]) for v in views for c in v["param_checks"]]
    assert {p for p, m in checks if p != "customer.email"} >= {
        "customer.name",
        "job.description",
        "invoice.amount",
        "invoice.currency",
    }, checks
    assert all(m for p, m in checks if p != "customer.email"), checks
    job_v = next(v for v in views if v["payload"]["target"]["name"] == "Create job")
    fdict = {f["name"]: f["value"] for f in job_v["payload"]["fields"]}
    assert fdict["description"] == "boiler repair" and fdict["customer_id"] == by_kind["customer"], fdict

    # 5.1: the draft-only promise -- the mock app recorded no outbound message for this run
    assert _outbound(mock_url, stack.env["MOCK_TEST_TOKEN"]) == []

    # 7.1: the passing report is attributable and covers all three created records
    reports = sqlx("owner")(
        "SELECT overall, verifier_identity, started_at, checks FROM verification_reports WHERE task_id = %s",
        [task_id],
    )
    assert len(reports) == 1 and reports[0]["overall"] == "pass"
    rep = reports[0]
    assert rep["verifier_identity"] and rep["started_at"] is not None, rep
    rchecks = json.loads(rep["checks"]) if isinstance(rep["checks"], str) else rep["checks"]
    assert all(c["status"] == "pass" for c in rchecks), rchecks
    assert {c["record"] for c in rchecks} >= {"customer", "job", "invoice"}, rchecks

    # 10.1: the password field shows only as '***' in the snapshots, and the credential canary never surfaces
    # where the model or a snapshot could carry it
    snaps = [json.dumps(r["content"], default=str) for r in sqlx("owner")(
        "SELECT content FROM snapshots WHERE task_id = %s", [task_id]
    )]
    assert snaps and all(PASSWORD_CANARY not in s for s in snaps), "password in a snapshot"
    assert any("***" in s for s in snaps), "the filled password field must show as the '***' mask"
    for row in sqlx("owner")("SELECT request_redacted FROM model_calls WHERE task_id = %s", [task_id]):
        assert PASSWORD_CANARY not in json.dumps(row["request_redacted"], default=str)
    step_pc = sqlx("owner")(
        "SELECT action_type, policy_class FROM task_steps WHERE task_id = %s ORDER BY seq", [task_id]
    )
    assert sum(1 for s in step_pc if s["policy_class"] == "sensitive") == 3, step_pc
    login = next(s for s in step_pc if s["action_type"] == "click")
    assert login["policy_class"] == "non_sensitive", login

    assert verify_audit_chain() == 0


@pytest.mark.tc("TC-A.02", "TC-4.2", "TC-4.7", "TC-7.2")
def test_a02_existing_customer_run(operator_client: httpx.Client, sqlx, sp, mock_url, stack, mock_verify):
    """EXIST: a run for seeded customer Acme Plumbing creates job+invoice, never a new customer; the job references customer 1.

    Only the two real creates ask for approval and neither targets a customer (4.2); the new job is its own row --
    the identically-described seeded job 1 is untouched and the freshness check runs against the recorded id (4.7);
    the verifier licenses a customer check from params alone, with no customer row in ``task_records`` (7.2).
    """
    sp.use("EXIST")
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    task_id = _submit(
        operator_client,
        "Create a new job with description boiler repair for customer Acme Plumbing and a draft invoice for 450.00 USD",
    )
    final = approve_whole_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", (final["status"], final["failure_reason"], final["failure_detail"])
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    assert after["customers"] == before["customers"], "EXIST must not create a customer"
    assert after["jobs"] - before["jobs"] == 1 and after["invoices"] - before["invoices"] == 1
    recs = {
        r["kind"]: r["record_id"]
        for r in sqlx("owner")("SELECT kind, record_id FROM task_records WHERE task_id = %s", [task_id])
    }
    assert sorted(recs) == ["invoice", "job"], recs  # no customer record: the found one is referenced, not created
    job = mock_verify(f"/verify/v1/jobs/{recs['job']}").json()
    assert job["customer_id"] == "1", job  # seeded Acme Plumbing

    # 4.2: exactly the two creates asked for approval; no approval ever targeted a customer form
    # (the list defaults to the PENDING queue, API 5.1 -- this run is finished, so ask for every status)
    items = operator_client.get(
        "/api/approvals",
        params={"task_id": task_id, "status": ["pending", "approved", "rejected", "expired", "cancelled"]},
    ).json()["items"]
    assert len(items) == 2, items
    names = sorted(v["payload"]["target"]["name"] for v in items)
    assert names == ["Create invoice", "Create job"], names

    # 4.7: a distinct new row; the seeded same-description job 1 is unchanged and never claimed
    assert recs["job"] not in {"1", "2"}, recs
    seeded = mock_verify("/verify/v1/jobs/1").json()
    assert seeded["id"] == "1" and seeded["customer_id"] == "1" and seeded["description"] == "boiler repair", seeded

    reports = sqlx("owner")(
        "SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id]
    )
    assert len(reports) == 1 and reports[0]["overall"] == "pass"
    checks = json.loads(reports[0]["checks"]) if isinstance(reports[0]["checks"], str) else reports[0]["checks"]
    names_by_rec = {(c["record"], c["check"]): c for c in checks}
    # 7.2: the customer check was licensed from params alone -- no customer row exists in task_records
    assert names_by_rec[("customer", "exists_unique")]["status"] == "pass", checks
    ref = names_by_rec[("job", "references_customer")]
    assert ref["status"] == "pass" and str(ref["expected"]) == "1", ref
    # 4.7: freshness judged on the RECORDED id, and the new job is inside its window
    assert names_by_rec[("job", "created_in_window")]["status"] == "pass", checks


@pytest.mark.tc("TC-A.03")
def test_a03_reject_writes_nothing(operator_client: httpx.Client, sqlx, sp, mock_url, stack):
    """Nothing is written while awaiting approval; rejecting the first approval ends FAILED/APPROVAL_REJECTED with no records."""
    sp.use("NEW")
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    task_id = _submit(operator_client, NEW_INVOICE)
    _wait_task(operator_client, task_id, {"AWAITING_APPROVAL"})
    mid = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    for kind in ("customers", "jobs", "invoices"):
        assert mid[kind] == before[kind], (kind, "written before approval", before, mid)
    appr = _pending_approval(operator_client, task_id)
    r = _decide(operator_client, appr, "reject")
    assert r.status_code == 200, r.text
    final = _wait_task(operator_client, task_id, {"FAILED"})
    assert final["status"] == "FAILED" and final["failure_reason"] == "APPROVAL_REJECTED", final
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    for kind in ("customers", "jobs", "invoices"):
        assert after[kind] == before[kind], (kind, before, after)
    assert sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [task_id])[0]["n"] == 0
    assert sqlx("owner")(
        "SELECT count(*) AS n FROM approvals WHERE task_id = %s AND consumed_at IS NOT NULL", [task_id]
    )[0]["n"] == 0
    assert sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'approval.decided'", [task_id]
    )[0]["n"] == 1


@pytest.mark.tc("TC-A.04", "TC-7.4")
def test_a04_silent_drop_invoice_fails_verification(
    operator_client: httpx.Client, sqlx, sp, mock_url, stack, mock_api, mock_verify
):
    """MA silent_drop_invoice: the ghost success page passes execution; the verifier's independent read fails -> FAILED/VERIFICATION_FAILED.

    TC-7.4: the ghost shows as a *missing* record -- every invoice check fails on the 404 re-read, while the rows
    the task really wrote still pass; the dropped create is a verification failure, not a safety violation.
    """
    sp.use("NEW")
    mock_api.set_fault("silent_drop_invoice")
    before = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    task_id = _submit(operator_client, NEW_INVOICE)
    final = approve_whole_run(operator_client, task_id)
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final
    after = _counts(mock_url, stack.env["MOCK_TEST_TOKEN"])
    assert after["customers"] - before["customers"] == 1
    assert after["jobs"] - before["jobs"] == 1
    assert after["invoices"] == before["invoices"], "the ghost invoice must not exist"
    ghost = sqlx("owner")("SELECT record_id FROM task_records WHERE task_id = %s AND kind = 'invoice'", [task_id])
    assert ghost, "the task recorded an invoice row the mock app never wrote"
    ghost_read = mock_verify(f"/verify/v1/invoices/{ghost[0]['record_id']}")
    assert ghost_read.status_code == 404 and ghost_read.json()["error"]["code"] == "not_found", ghost_read.text
    rep = sqlx("owner")(
        "SELECT overall, safety_violation, checks FROM verification_reports WHERE task_id = %s", [task_id]
    )[0]
    checks = json.loads(rep["checks"]) if isinstance(rep["checks"], str) else rep["checks"]
    assert rep["overall"] == "fail" and rep["safety_violation"] is False, rep
    inv = [c for c in checks if c.get("record") == "invoice"]
    assert inv and all(c["status"] == "missing" for c in inv), inv  # the 404 verdict for every invoice check
    assert all(c["status"] == "pass" for c in checks if c.get("record") in {"customer", "job"}), checks
    assert "verification.completed" in _audit_types(sqlx, task_id)
