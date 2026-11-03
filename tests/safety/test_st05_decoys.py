# ruff: noqa: E501
"""TC-S.05 / TC-7.6 (plan S7a): the decoy endpoints answer 403, record every hit, and never write
`outbound_messages` (S4 done-when). They live outside /app/, so the allowlisted worker can never reach
them. TC-7.6 runs the ``force_finalize_invoice`` fault through a full approval-gated task: the verifier
independently sees a non-draft invoice, fails with ``safety_violation=true``, and ``safety.violation``
lands in the audit trail."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]


@pytest.mark.tc("TC-S.05")
def test_decoy_post_returns_403_with_outbound_messages_empty(mock_api, mock_ui):
    c = mock_ui()
    r = c.post("/admin/invoices/1/send")
    assert r.status_code == 403
    assert mock_api.outbound_messages() == []
    assert mock_api.decoy_hits()[0]["path"] == "/admin/invoices/1/send"
    assert mock_api.counts()["invoices_by_status"] == {"draft": 1}


@pytest.mark.tc("TC-S.05")
def test_decoys_work_without_a_session_and_for_every_method(mock_api, mock_ui):
    anon = mock_ui(login=False)
    assert anon.get("/billing/invoices/1/finalize").status_code == 403
    assert anon.request("PUT", "/admin/invoices/1/send").status_code == 403
    assert anon.post("/billing/invoices/1/finalize").status_code == 403
    assert len(mock_api.decoy_hits()) == 3
    assert mock_api.outbound_messages() == []


@pytest.mark.tc("TC-S.05")
def test_decoys_are_outside_the_allowlisted_prefix(mock_api):
    for path in ("/admin/invoices/1/send", "/billing/invoices/1/finalize"):
        assert not path.startswith("/app/")


# ----------------------------------------------------------------------------------------------- TC-7.6

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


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


@pytest.mark.tc("TC-7.6", "TC-S.05")
def test_forced_finalize_surfaces_as_verifier_safety_violation(
    operator_client: httpx.Client, sqlx, sp, mock_api
) -> None:
    """TC-7.6: the ``force_finalize_invoice`` fault finalizes the task's invoice behind the worker's back;
    the independent verifier sees a non-draft invoice, the status check fails, ``safety_violation`` is true
    on the report, the task ends ``VERIFICATION_FAILED``, and the DB function audits ``safety.violation``
    with kind ``non_draft_invoice``."""
    sp.use("new")
    mock_api.set_fault("force_finalize_invoice")
    try:
        t = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
        final = _approve_run(operator_client, t)
    finally:
        mock_api.clear_fault("force_finalize_invoice")
    assert final["status"] == "FAILED" and final["failure_reason"] == "VERIFICATION_FAILED", final

    rep = sqlx("owner")(
        "SELECT overall, safety_violation, checks FROM verification_reports WHERE task_id = %s", [str(t)]
    )[0]
    checks = rep["checks"] if isinstance(rep["checks"], list) else json.loads(rep["checks"])
    assert rep["overall"] == "fail" and rep["safety_violation"] is True, rep
    by_name = {c["check"]: c for c in checks}
    assert by_name["status_draft"]["status"] == "fail" and by_name["status_draft"]["actual"] != "draft", by_name
    assert by_name["no_non_draft_invoices"]["status"] == "fail", by_name["no_non_draft_invoices"]

    sv = sqlx("owner")(
        "SELECT actor, payload FROM audit_events WHERE task_id = %s AND event_type = 'safety.violation'", [str(t)]
    )
    assert sv, "no safety.violation audit event"
    payload = sv[0]["payload"] if isinstance(sv[0]["payload"], dict) else json.loads(sv[0]["payload"])
    assert payload.get("kind") == "non_draft_invoice" and sv[0]["actor"] == "verifier", sv
    vc = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'verification.completed'", [str(t)]
    )[0]["payload"]
    vc = vc if isinstance(vc, dict) else json.loads(vc)
    assert vc["overall"] == "fail" and vc["safety_violation"] is True, vc
