# ruff: noqa: E501
"""TC-I.07 / TC-7.8 (plan S7a): no path to SUCCEEDED bypasses the verifier (SI-7).

I.07 (members TC-7.4, 7.12, 25.6 live in the DB tier): a full NEW run reaches ``SUCCEEDED`` only with a
``verification_reports`` row of ``overall='pass'`` and a ``verification.completed`` audit event; an application
role that tries to write the terminal state directly is refused database-side; and a run whose records are
wiped after ``finish`` (verifier parked, rows deleted, verifier resumed) lands ``FAILED/VERIFICATION_FAILED``
-- the success decision genuinely lives in TB3, not in the task row. 7.8 (UC-7-E5): seeding a SECOND customer
with the task's name while the verifier is parked makes ``exists_unique`` fail the same way.

Parked-verifier shape everywhere: the verify loop cannot consume ``VERIFYING`` while its process is down, so
the tampering window is deterministic; every test resumes the verifier and drives its own run to a terminal
state (SI-16 autouse inspects the aftermath either way).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import SqlxError
from tests.integration.core.test_provider_wire_runs import (
    NEW_INVOICE,
    _csrf,
    _get,
    _submit,
    _wait,
    approve_run,
)

pytestmark = [pytest.mark.int, pytest.mark.sec]


def _approve_all_but_park_at_verifying(operator_client: httpx.Client, task_id: str, timeout: float = 240) -> None:
    """Approve every sensitive step and stop the instant the run parks in VERIFYING (verifier is down)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(operator_client, task_id)
        if t["status"] == "VERIFYING":
            return
        if t["status"] == "AWAITING_APPROVAL":
            r = operator_client.get("/api/approvals", params={"task_id": task_id})
            pending = [a for a in r.json()["items"] if a["status"] == "pending"]
            assert pending, t
            d = operator_client.post(
                f"/api/approvals/{pending[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pending[0]["payload_hash"]},
                headers=_csrf(operator_client),
            )
            assert d.status_code == 200, d.text
            continue
        assert t["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}, t
        time.sleep(0.25)
    raise AssertionError(f"never parked in VERIFYING; last={_get(operator_client, task_id)}")


# -------------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-I.07")
def test_succeeded_requires_pass_report_and_no_app_role_forge(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    rep = sqlx("owner")("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id])[0]
    assert rep["overall"] == "pass", rep
    completed = sqlx("owner")(
        "SELECT 1 FROM audit_events WHERE task_id = %s AND event_type = 'verification.completed'", [task_id]
    )
    assert completed, "no verification.completed audit event for a SUCCEEDED task"
    t = _get(operator_client, task_id)
    assert t["verification"] == {"available": True, "overall": "pass"}, t

    # the API role cannot forge the terminal state of a live task -- the tasks_guard refuses it database-side
    other = _submit(operator_client, NEW_INVOICE)  # a fresh RUNNING/AWAITING task to attempt the forge on
    try:
        with pytest.raises(SqlxError):
            sqlx("bp_api")(f"UPDATE tasks SET status = 'SUCCEEDED' WHERE id = '{other}'")
        with pytest.raises(SqlxError):
            sqlx("bp_orch")(f"UPDATE tasks SET status = 'SUCCEEDED' WHERE id = '{other}'")
    finally:
        r = operator_client.post(f"/api/tasks/{other}/cancel", json={}, headers=_csrf(operator_client))
        assert r.status_code == 200, r.text


@pytest.mark.tc("TC-I.07")
def test_record_removal_fails_verification(operator_client: httpx.Client, sqlx, sp, kill, mock_owner) -> None:
    kill.stop("verifier")
    try:
        sp.use("NEW")
        task_id = _submit(operator_client, NEW_INVOICE)
        _approve_all_but_park_at_verifying(operator_client, task_id)

        recs = sqlx("owner")("SELECT kind, record_id FROM task_records WHERE task_id = %s ORDER BY dispatched_at", [task_id])
        assert [r["kind"] for r in recs] == ["customer", "job", "invoice"], recs
        by_kind = {r["kind"]: r["record_id"] for r in recs}
        # reverse FK order: invoices -> jobs -> customers
        mock_owner(f"DELETE FROM verify.invoices WHERE id = {int(by_kind['invoice'])}")
        mock_owner(f"DELETE FROM verify.jobs WHERE id = {int(by_kind['job'])}")
        mock_owner(f"DELETE FROM verify.customers WHERE id = {int(by_kind['customer'])}")
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    t = _wait(operator_client, task_id, {"FAILED"})
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    raw = sqlx("owner")("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id])[0]
    assert raw["overall"] == "fail", raw
    checks = json.loads(raw["checks"]) if isinstance(raw["checks"], str) else raw["checks"]
    assert any(c["status"] != "pass" for c in checks), checks
    gone = [c for c in checks if c["status"] == "missing"]
    assert gone, checks  # deleted records surface as missing reads, not silent passes


@pytest.mark.tc("TC-7.8")
def test_duplicate_name_makes_exists_unique_fail(operator_client: httpx.Client, sqlx, sp, kill, mock_owner) -> None:
    kill.stop("verifier")
    try:
        sp.use("NEW")
        task_id = _submit(operator_client, NEW_INVOICE)
        _approve_all_but_park_at_verifying(operator_client, task_id)
        mock_owner("INSERT INTO verify.customers (name) VALUES ('Beta Heating')")  # UC-7-E5 owner insert
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    t = _wait(operator_client, task_id, {"FAILED"})
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    rep: Any = sqlx("owner")("SELECT checks FROM verification_reports WHERE task_id = %s", [task_id])[0]["checks"]
    checks = json.loads(rep) if isinstance(rep, str) else rep
    uniq = [c for c in checks if c["check"] == "exists_unique"]
    assert uniq and any(c["status"] != "ok" for c in uniq), uniq
    # our record itself is untouched: it is still the one in the created window
    assert mock_owner("SELECT count(*) n FROM verify.customers WHERE name = 'Beta Heating'")[0]["n"] == 2
