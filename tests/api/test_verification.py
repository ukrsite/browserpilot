# ruff: noqa: E501
"""GET /api/tasks/{id}/verification (API contracts 4.7, §2.6; TC-22.4 / TC-22.5)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import as_role, assert_envelope

pytestmark = pytest.mark.db

REPORT_KEYS = {
    "task_id",
    "scope",
    "overall",
    "safety_violation",
    "verifier_identity",
    "started_at",
    "completed_at",
    "checks",
}
CHECK_KEYS = {"record", "check", "status", "expected", "actual", "attempts"}


@pytest.mark.tc("TC-22.4")
def test_verification_status_by_task_state(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    for state in ("PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING"):
        t = scn.task(state=state)
        r = SQLX.arun(client.get(f"/api/tasks/{t.id}/verification"))
        assert_envelope(r, "VERIFICATION_PENDING", 409)

    ok = scn.task(state="SUCCEEDED")
    r = SQLX.arun(client.get(f"/api/tasks/{ok.id}/verification"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == REPORT_KEYS, sorted(v)
    assert v["task_id"] == str(ok.id)
    assert v["scope"] == "customer" and v["overall"] == "pass" and v["safety_violation"] is False
    assert v["verifier_identity"] == "verifier-1"
    assert v["started_at"] and v["completed_at"]
    assert v["checks"], "pass report carries its check rows"
    for c in v["checks"]:
        assert set(c) == CHECK_KEYS, sorted(c)
        assert c["status"] in {"pass", "fail", "unreadable", "missing"}
        assert isinstance(c["attempts"], list) and c["attempts"], (
            "every check carries at least one attempt"
        )
        for a in c["attempts"]:
            assert set(a) == {"at", "outcome", "detail"}, sorted(a)
            assert a["outcome"] in {"ok", "error", "not_found"}

    fail = scn.task(state="VERIFYING")
    fail.complete("fail")
    v = (SQLX.arun(client.get(f"/api/tasks/{fail.id}/verification"))).json()
    assert v["overall"] == "fail" and any(c["status"] == "fail" for c in v["checks"])

    # terminal task without a report: 404 VERIFICATION_NOT_AVAILABLE, reason_code carries the cause
    rej = scn.task(state="AWAITING_APPROVAL")
    rej.decide("reject")
    r = SQLX.arun(client.get(f"/api/tasks/{rej.id}/verification"))
    err = assert_envelope(r, "VERIFICATION_NOT_AVAILABLE", 404)
    assert err["reason_code"] == "APPROVAL_REJECTED"

    ver_c = scn.task(state="VERIFYING")
    ver_c.to_cancelled()
    r = SQLX.arun(client.get(f"/api/tasks/{ver_c.id}/verification"))
    assert_envelope(r, "VERIFICATION_NOT_AVAILABLE", 404)

    assert_envelope(
        SQLX.arun(client.get(f"/api/tasks/{uuid.uuid4()}/verification")), "NOT_FOUND", 404
    )


@pytest.mark.tc("TC-22.5")
def test_verification_unauthenticated_and_unknown(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    as_role(SQLX, client)
    t = scn.task(state="SUCCEEDED")
    token = client.cookies.get("bp_session")
    client.cookies.clear()
    assert_envelope(
        SQLX.arun(client.get(f"/api/tasks/{t.id}/verification")), "UNAUTHENTICATED", 401
    )
    client.cookies.set("bp_session", token or "")
    assert (SQLX.arun(client.get(f"/api/tasks/{t.id}/verification"))).status_code == 200
    assert_envelope(
        SQLX.arun(client.get(f"/api/tasks/{uuid.uuid4()}/verification")), "NOT_FOUND", 404
    )
    # auditors may read verification reports too
    au = as_role(SQLX, client, role="auditor")  # noqa: F841
    assert (SQLX.arun(client.get(f"/api/tasks/{t.id}/verification"))).status_code == 200
