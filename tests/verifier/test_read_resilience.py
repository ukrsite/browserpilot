# ruff: noqa: E501
"""Read resilience: FR-53 retry envelope and fault mapping (TC-7.7, TC-7.19).

Per read: at most 3 attempts (the initial read plus 2 retries) ``read_retry_seconds`` apart, every attempt
recorded in the check's ``attempts`` array (contracts 2.6). Transport failure / 401 / 5xx after 3 attempts
is ``unreadable``; a recorded id that never appears (404 on a by-id read) is ``missing`` (11.3).
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.tc_marker import soft_budget
from tests.verifier.conftest import (
    customer_params,
    make_verifying_task,
    next_rid,
    read_report,
    report_rows,
)

pytestmark = pytest.mark.db

CUSTOMERS_PATH = "/verify/v1/customers"


def _first_unreadable(rep: dict[str, Any]) -> dict[str, Any]:
    bad = [c for c in rep["checks"] if c["status"] == "unreadable"]
    assert bad, rep["checks"]
    return bad[0]


@pytest.mark.tc("TC-7.7")
def test_unreachable_service_is_unreadable_not_pass(SQLX: Any, scn, verifier_services):  # noqa: N803
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("mock-verify is down", request=request)

    cust = next_rid()
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, None, handler=down, retry_seconds=0.02)
    assert SQLX.arun(svc.verify_one()) is True
    assert t.status == "FAILED"
    assert (
        SQLX.val("bp_owner", "SELECT failure_reason FROM tasks WHERE id = $1", t.id)
        == "VERIFICATION_FAILED"
    )
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "fail"
    check = _first_unreadable(rep)
    assert check["record"] == "customer" and check["check"] == "exists_unique"
    assert len(check["attempts"]) == 3, check
    assert {a["outcome"] for a in check["attempts"]} == {"error"}


@pytest.mark.tc("TC-7.7")
def test_wrong_key_401_is_unreadable_not_pass(SQLX: Any, scn, verifier_services, fake_store):  # noqa: N803
    cust = next_rid()
    fake_store.add_customer(
        cust, "Beta Heating"
    )  # the data would pass — only the credential is wrong
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, fake_store, api_key="wrong-verifier-key", retry_seconds=0.02)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "fail" and t.status == "FAILED"
    check = _first_unreadable(rep)
    assert len(check["attempts"]) == 3 and all(a["outcome"] == "error" for a in check["attempts"])
    assert any("HTTP 401" in str(a["detail"]) for a in check["attempts"]), check


@pytest.mark.tc("TC-7.7")
def test_persistent_5xx_is_unreadable_not_pass(SQLX: Any, scn, verifier_services):  # noqa: N803
    def flaky_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"code": "internal", "message": "boom"}})

    cust = next_rid()
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, None, handler=flaky_500, retry_seconds=0.02)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "fail" and t.status == "FAILED"
    check = _first_unreadable(rep)
    assert len(check["attempts"]) == 3 and all(a["outcome"] == "error" for a in check["attempts"])


@pytest.mark.tc("TC-7.19")
def test_visible_on_second_attempt_passes_after_one_retry(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    """k=2: the record becomes visible for the 2nd read; the retry spacing follows the configured interval."""
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.faults[CUSTOMERS_PATH] = 2
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(
        SQLX, fake_store, retry_seconds=1.0
    )  # scaled 2 s default for test speed
    t0 = time.monotonic()
    assert SQLX.arun(svc.verify_one()) is True
    elapsed = time.monotonic() - t0
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "pass" and t.status == "SUCCEEDED"
    check = report_rows(rep)["customer.exists_unique"]
    assert len(check["attempts"]) == 2, check
    assert [a["outcome"] for a in check["attempts"]] == ["not_found", "ok"]
    assert elapsed >= 0.9, "retried without honoring the retry interval"
    soft_budget("TC-7.19", "k2-two-reads-in-window", elapsed, 5.0)
    # the shipped default really is 2 s apart (FR-53): settings, not scaled here
    from browserpilot.verifier.settings import VerifierSettings  # noqa: PLC0415, I001

    assert VerifierSettings.model_fields["read_retry_seconds"].default == 2.0
    assert VerifierSettings.model_fields["read_attempts"].default == 3


@pytest.mark.tc("TC-7.19")
def test_visible_on_third_attempt_passes_on_last_attempt(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.faults[CUSTOMERS_PATH] = 3
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, fake_store, retry_seconds=0.05)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "pass" and t.status == "SUCCEEDED"
    check = report_rows(rep)["customer.exists_unique"]
    assert len(check["attempts"]) == 3, check
    assert [a["outcome"] for a in check["attempts"]] == ["not_found", "not_found", "ok"]


@pytest.mark.tc("TC-7.19")
def test_visible_only_after_the_budget_fails_at_three_attempts(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    """k=4: the 4th read would succeed but is never made — exactly 3 attempts, the check never passes.

    Contracts 11.3 maps a 404 on a recorded id to ``missing``; the QA line (TC-7.19) words the same
    outcome ``unreadable``. Both fail the task; the attempt count is the assertion that must not move.
    """
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    fake_store.faults[CUSTOMERS_PATH] = 4
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    svc = verifier_services.make(SQLX, fake_store, retry_seconds=0.02)
    assert SQLX.arun(svc.verify_one()) is True
    rep = read_report(SQLX, t.id)
    assert rep["overall"] == "fail" and t.status == "FAILED"
    check = report_rows(rep)["customer.exists_unique"]
    assert check["status"] in {"unreadable", "missing"}, check
    assert len(check["attempts"]) == 3, check
    assert all(a["outcome"] == "not_found" for a in check["attempts"])
    assert fake_store.attempt_count[CUSTOMERS_PATH] == 3  # the 4th read was never issued
