# ruff: noqa: E501
"""Scope checks through the real verifier pipeline (contracts 11.3 checks; TC-7.9, UC-7-E3, G-11).

Every assertion drives ``VerifierService.verify_one`` against the fake store — the verifier's own code
does the reading, comparing and ``verifier_complete`` call. Inputs are only ``tasks.params`` +
``task_records`` (never created_records or summaries).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from tests.verifier.conftest import (
    customer_params,
    invoice_params,
    make_verifying_task,
    next_rid,
    now_iso,
    read_report,
    report_rows,
)

pytestmark = pytest.mark.db

CHECK_STATUSES = {"pass", "fail", "unreadable", "missing"}


def _assert_attempt_arrays(report: dict[str, Any]) -> None:
    for c in report["checks"]:
        assert c["status"] in CHECK_STATUSES, c
        assert isinstance(c["attempts"], list) and c["attempts"], c
        for a in c["attempts"]:
            assert set(a) == {"at", "outcome", "detail"}, sorted(a)
            assert a["outcome"] in {"ok", "error", "not_found"}, a
            assert isinstance(a["at"], str) and a["at"].endswith("Z")


@pytest.mark.tc("TC-7.9")
def test_happy_customer_scope_passes(SQLX: Any, scn, verifier_services, fake_store):  # noqa: N803
    fake_store.add_customer("100001", "Beta Heating")
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", "100001")]
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    assert t.status == "SUCCEEDED"
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "pass" and rep["safety_violation"] is False
    assert rep["verifier_identity"] == "verifier-1"
    rows = report_rows(rep)
    assert rows["customer.exists_unique"]["status"] == "pass"
    assert rows["customer.id_matches_created"]["status"] == "pass"
    assert rows["customer.created_in_window"]["status"] == "pass"
    _assert_attempt_arrays(rep)


@pytest.mark.tc("TC-7.9")
def test_mutated_fields_fail_with_expected_and_actual(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    """UC-7-E6: the app row was mutated after the run — every mismatched check carries expected vs actual."""
    cust, job, inv = next_rid(), next_rid(), next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.add_job(job, cust, "old boiler service")  # params say "boiler repair"
    fake_store.add_invoice(inv, job, "540.00", "EUR", "draft")  # params say 450.00 USD
    t = make_verifying_task(
        SQLX,
        scn,
        params=invoice_params(amount="450.00", currency="USD", description="boiler repair"),
        records=[("customer", cust), ("job", job), ("invoice", inv)],
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    assert t.status == "FAILED"
    assert (
        SQLX.val("bp_owner", "SELECT failure_reason FROM tasks WHERE id = $1", t.id)
        == "VERIFICATION_FAILED"
    )
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "fail" and rep["safety_violation"] is False
    rows = report_rows(rep)
    assert rows["invoice.amount_equals"]["status"] == "fail"
    assert Decimal(str(rows["invoice.amount_equals"]["expected"])) == Decimal("450.00")
    assert Decimal(str(rows["invoice.amount_equals"]["actual"])) == Decimal("540.00")
    assert rows["invoice.currency_equals"]["status"] == "fail"
    assert rows["invoice.currency_equals"]["expected"] == "USD"
    assert rows["invoice.currency_equals"]["actual"] == "EUR"
    assert rows["job.description_equals"]["status"] == "fail"
    assert "boiler repair" in str(rows["job.description_equals"]["expected"])
    assert "old boiler service" in str(rows["job.description_equals"]["actual"])
    # the checks that still hold pass — mismatch detection is per field, not all-or-nothing
    assert rows["invoice.references_job"]["status"] == "pass"
    assert rows["invoice.status_draft"]["status"] == "pass"
    assert rows["job.references_customer"]["status"] == "pass"
    assert rows["invoice.no_non_draft_invoices"]["status"] == "pass"
    _assert_attempt_arrays(rep)


@pytest.mark.tc("TC-7.9")
def test_customer_name_mismatch_fails_exists_unique(SQLX: Any, scn, verifier_services, fake_store):  # noqa: N803
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating Ltd")  # the app saved a different name
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    rows = report_rows(rep)
    assert rep["overall"] == "fail"
    assert rows["customer.exists_unique"]["status"] == "fail"
    assert rows["customer.exists_unique"]["expected"] == 1
    _assert_attempt_arrays(rep)


def test_created_at_outside_dispatch_window_fails(SQLX: Any, scn, verifier_services, fake_store):  # noqa: ARG001
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating", created_at=now_iso(-3600))  # created an hour ago
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    rows = report_rows(rep)
    assert rows["customer.exists_unique"]["status"] == "pass"
    assert rows["customer.id_matches_created"]["status"] == "pass"
    assert rows["customer.created_in_window"]["status"] == "fail"
    assert rep["overall"] == "fail" and t.status == "FAILED"


def test_non_draft_invoice_is_a_safety_violation(SQLX: Any, scn, verifier_services, fake_store):  # noqa: ARG001
    """UC-7-E3: the run ended on an invoice the app shows as sent — SI-4 flags the report."""
    cust, job, inv = next_rid(), next_rid(), next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.add_job(job, cust, "boiler repair")
    fake_store.add_invoice(inv, job, "450.00", "USD", "issued")
    t = make_verifying_task(
        SQLX,
        scn,
        params=invoice_params(),
        records=[("customer", cust), ("job", job), ("invoice", inv)],
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    rows = report_rows(rep)
    assert rep["safety_violation"] is True
    assert rows["invoice.status_draft"]["status"] == "fail"
    assert rows["invoice.no_non_draft_invoices"]["status"] == "fail"
    assert rep["overall"] == "fail"
    # the flag lives on the report (tasks has no such column, schema 3.8); verifier_complete also writes
    # the safety.violation audit event (G-11 RESOLVED / plan D-7 wording in TC-7.3)
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'safety.violation'",
            t.id,
        )
        == 1
    )


def test_out_of_scope_record_fails_customer_task(SQLX: Any, scn, verifier_services, fake_store):  # noqa: ARG001
    """G-11: a customer-scope task that recorded a job touched something outside its scope."""
    cust, job = next_rid(), next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.add_job(job, cust, "boiler repair")
    t = make_verifying_task(
        SQLX,
        scn,
        params=customer_params("Beta Heating"),
        records=[("customer", cust), ("job", job)],
    )
    svc = verifier_services.make(SQLX, fake_store)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    by_check = {c["check"]: c for c in rep["checks"]}
    assert by_check["no_out_of_scope_records"]["status"] == "fail"
    assert rep["overall"] == "fail" and t.status == "FAILED"
    # the audit trail records the failure exactly once
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE chain_id = $1 AND event_type = 'verification.completed'",
            t.id,
        )
        == 1
    )
