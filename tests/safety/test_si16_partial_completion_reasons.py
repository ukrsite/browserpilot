# ruff: noqa: E501
"""TC-I.16 (plan S7a): the suite-wide partial-completion / failure-reason invariant.

The enforcement lives in the autouse hook ``tests/fixtures/plugins/si16_invariant.py``, which after EVERY
int/e2e test re-reads every task row and asserts: (1) each ``FAILED`` task carries exactly one FR-48 code and
(2) each non-``SUCCEEDED`` task with ``task_records`` mirrors them in ``created_records`` (the UI's
``partially_completed``). This file carries the two halves the hook itself cannot: the pure predicate's
self-test (a code-less FAILED row is uninsertable -- the ``tasks_failed_has_one_code`` CHECK forbids it --
which is exactly why the predicate, not the DB, needs its own test) and one live run through the real hook
SQL: a customer-approved / job-rejected task (the TC-6.5 shape) must leave the whole table invariant-clean.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.si16_invariant import check_si16, si16_violations
from tests.integration.core.test_approval_flow import _awaiting
from tests.integration.core.test_provider_wire_runs import NEW_INVOICE, _csrf, _get, _submit

pytestmark = pytest.mark.int


def _row(**over: Any) -> dict[str, Any]:
    base = {"id": "00000000-0000-0000-0000-000000000001", "status": "SUCCEEDED", "failure_reason": None,
            "created_records": [], "observed": []}
    return {**base, **over}


@pytest.mark.unit
@pytest.mark.tc("TC-I.16")
def test_si16_predicate_selftest() -> None:
    assert si16_violations([]) == []
    assert si16_violations([_row(), _row(status="FAILED", failure_reason="PLAN_EXHAUSTED",
                                         created_records=[{"kind": "customer", "id": "7"}], observed=["customer:7"])]) == []
    bad_codeless = si16_violations([_row(status="FAILED")])
    assert len(bad_codeless) == 1 and "without an FR-48 code" in bad_codeless[0], bad_codeless
    bad_unmirrored = si16_violations([_row(status="CANCELLED", observed=["customer:7"])])
    assert len(bad_unmirrored) == 1 and "not listed in created_records" in bad_unmirrored[0], bad_unmirrored
    # a SUCCEEDED task is outside clause 2 by definition (its truth is the verifier's job, TC-7.x)
    assert si16_violations([_row(status="SUCCEEDED", observed=["customer:7"])]) == []
    assert si16_violations([_row(status="RUNNING", failure_reason="X")]) == []  # RUNNING carries no code duty


@pytest.mark.tc("TC-I.16")
def test_rejected_run_keeps_whole_table_invariant_clean(operator_client: httpx.Client, sqlx, sp, stack) -> None:
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    a1 = _awaiting(operator_client, task_id)
    assert operator_client.post(
        f"/api/approvals/{a1['id']}/decision",
        json={"decision": "approve", "payload_hash": a1["payload_hash"]}, headers=_csrf(operator_client),
    ).status_code == 200
    a2 = _awaiting(operator_client, task_id)
    assert operator_client.post(
        f"/api/approvals/{a2['id']}/decision",
        json={"decision": "reject", "payload_hash": a2["payload_hash"], "reason": "stop"},
        headers=_csrf(operator_client),
    ).status_code == 200

    t = _get(operator_client, task_id)
    assert t["status"] == "FAILED" and t["partially_completed"] is True, t
    recs = sqlx("owner")("SELECT kind, record_id FROM task_records WHERE task_id = %s", [task_id])
    assert [r["kind"] for r in recs] == ["customer"], recs
    assert not check_si16(stack), "the live hook predicate found a violation this test introduced"
