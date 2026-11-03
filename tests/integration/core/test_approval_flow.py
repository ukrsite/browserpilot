# ruff: noqa: E501
"""TC-6.1 / TC-6.5 / TC-6.7 / TC-6.15 / TC-6.16 / TC-6.25 (plan S7a): the approval decision path.

6.1: approving the customer step runs through the ``approval_decide`` definer -- identity from the SESSION
(never the request), the task flips ``AWAITING_APPROVAL->RUNNING`` in the same transaction, wait seconds
accumulate, the audit order is decided -> dispatched -> executed, dispatch consumes the approval BEFORE the
worker executes, and exactly one record is created. 6.5: approve the customer, reject the job ->
``FAILED/APPROVAL_REJECTED`` with the customer kept in the app and the task flagged partially completed.
6.7 (TAP): a rejection wakes the run coroutine at once -- the worker context is DELETEd immediately and no
dispatch follows. 6.15: cancelling while awaiting marks the approval ``cancelled``; a later decision answers
``APPROVAL_CANCELLED``, not ``TASK_NOT_AWAITING_APPROVAL`` (X-17). 6.16: a wrong ``payload_hash`` is a 409
with the approval still pending, audited as ``approval.invalid_attempt`` -- no failure recorded. 6.25 (SEC):
the credential ``fill`` uses ``value_ref`` -- the ref NAME is what every stored surface shows and the secret
VALUE appears nowhere in the DB, the API or the approval payloads (the UI half lands in S8; the display is a
ref-name/``[REDACTED]`` mask, not the QA row's literal ``[secret:...]`` wording -- reported, not faked).

``/ready``-independent: every test ends its run (cancel or full approve) so the next one starts clean; the
SI-4/SI-16 autouse invariants observe every run's aftermath.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

from tests.integration.core.test_provider_wire_runs import (
    NEW_INVOICE,
    TERMINAL,
    _csrf,
    _get,
    _pending_approval,
    _submit,
    approve_run,
)

pytestmark = [pytest.mark.int]


# --------------------------------------------------------------------------------------------- helpers


def _awaiting(operator_client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    """Wait for the next AWAITING_APPROVAL and return its pending approval view."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(operator_client, task_id)
        if t["status"] == "AWAITING_APPROVAL":
            return _pending_approval(operator_client, task_id)
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"never reached AWAITING_APPROVAL; last={_get(operator_client, task_id)}")


def _audit(sqlx: Any, task_id: str, event_type: str | None = None) -> list[dict[str, Any]]:
    where = "task_id = %s" + (" AND event_type = %s" if event_type else "")
    args: list[Any] = [task_id] + ([event_type] if event_type else [])
    return sqlx("owner")(
        f"SELECT id, seq, event_type, step_id, payload, created_at FROM audit_events WHERE {where} ORDER BY id",
        args,
    )


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str, **over: Any) -> httpx.Response:
    body = {"decision": decision, "payload_hash": appr["payload_hash"], **over}
    return client.post(f"/api/approvals/{appr['id']}/decision", json=body, headers=_csrf(client))


def _cancel(client: httpx.Client, task_id: str) -> httpx.Response:
    return client.post(f"/api/tasks/{task_id}/cancel", json={}, headers=_csrf(client))


def _start_new(operator_client: httpx.Client, sp) -> str:
    sp.use("NEW")
    return _submit(operator_client, NEW_INVOICE)


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-6.1")
def test_approve_customer_definer_path(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    task_id = _start_new(operator_client, sp)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()
    olivia = sqlx("owner")("SELECT id FROM users WHERE username = 'olivia'")[0]["id"]
    wait_before = int(sqlx("owner")("SELECT approval_wait_seconds w FROM tasks WHERE id = %s", [task_id])[0]["w"])
    time.sleep(1.2)  # a same-second decision would truncate the wait delta to zero

    t0 = time.monotonic()
    r = _decide(operator_client, appr, "approve")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"approval", "task"}, set(body)
    assert body["approval"]["status"] == "approved"
    assert body["approval"]["decided_by"] is not None
    assert body["approval"]["decided_by"]["id"] == str(olivia), "decided_by must come from the session"

    # the run coroutine continues within 2 s of the decision: dispatch audited inside the window (NFR-9/10)
    deadline = t0 + 2.5
    dispatch: list[Any] = []
    while not dispatch:
        assert time.monotonic() < deadline, "no dispatch within 2 s of approval"
        time.sleep(0.1)
        dispatch = sqlx("owner")(
            "SELECT id FROM audit_events WHERE task_id = %s AND step_id = %s AND event_type = 'action.dispatched'",
            [task_id, appr["step_id"]],
        )

    # (no live-status assertion here -- by the time this reads, the fast scripted loop may already await the
    # NEXT approval; the AWAITING_APPROVAL->RUNNING flip is proven by the task.state_changed audit below)
    row = sqlx("owner")(
        "SELECT a.status s, a.consumed_at IS NOT NULL consumed, a.decided_by = %s as_self,"
        " t.approval_wait_seconds w"
        " FROM approvals a, tasks t WHERE a.id = %s AND t.id = %s",
        [olivia, appr["id"], task_id],
    )[0]
    assert row["s"] == "approved" and row["as_self"], row
    assert int(row["w"]) > wait_before, (wait_before, row)  # AWAITING time excluded from the limits clock, counted here
    assert row["consumed"], "the dispatch transaction must consume the approval"

    deadline = t0 + 15.0  # the executed row lands after the dispatch transaction returns to the worker
    ok: list[Any] = []
    while not ok:
        assert time.monotonic() < deadline, "action.executed never recorded for the approved step"
        time.sleep(0.1)
        ok = sqlx("owner")(
            "SELECT a.consumed_at <= e.created_at ok FROM approvals a"
            " JOIN audit_events e ON e.step_id = a.step_id AND e.event_type = 'action.executed'"
            " WHERE a.id = %s",
            [appr["id"]],
        )
    assert ok[0]["ok"], "approval consumed only after the worker executed"

    events = _audit(sqlx, task_id)
    step_ev = {ev["event_type"]: ev["id"] for ev in events if str(ev["step_id"]) == str(appr["step_id"])}
    assert (
        step_ev["approval.decided"] < step_ev["action.dispatched"] < step_ev["action.executed"]
    ), step_ev
    # the earliest ->RUNNING is intake's PENDING->RUNNING; the approval flip must be a LATER one
    running = [
        ev["id"] for ev in events if ev["event_type"] == "task.state_changed" and ev["payload"].get("to") == "RUNNING"
    ]
    assert any(rid > step_ev["approval.decided"] for rid in running), (running, step_ev["approval.decided"])

    recs: list[Any] = []
    deadline = time.monotonic() + 10.0
    while not recs:
        assert time.monotonic() < deadline, "task record never registered"
        time.sleep(0.1)
        recs = sqlx("owner")("SELECT kind, record_id FROM task_records WHERE task_id = %s", [task_id])
    assert [r["kind"] for r in recs] == ["customer"], recs  # exactly one record created so far
    after = mock_api.counts()
    assert after["customers"] == before["customers"] + 1, (before, after)
    assert after["jobs"] == before["jobs"] and after["invoices"] == before["invoices"]

    _cancel(operator_client, task_id)  # bound the run; its tail belongs to other cases


@pytest.mark.tc("TC-6.3")
def test_reject_at_the_customer_approval_terminates_in_the_decision_txn(
    operator_client: httpx.Client, sqlx, sp, mock_api
) -> None:
    """TC-6.3: rejecting the FIRST (customer) approval flips the approval to ``rejected`` and the task to
    ``FAILED/APPROVAL_REJECTED`` inside the decision transaction itself -- mock counts unchanged, the
    approver identity is carried in the audit row, no VERIFYING state and no verification report exist."""
    task_id = _start_new(operator_client, sp)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()

    r = _decide(operator_client, appr, "reject", reason="wrong customer")
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["status"] == "rejected", r.json()

    t = _get(operator_client, task_id)  # already terminal -- the decision transaction ended the task
    assert t["status"] == "FAILED" and t["failure_reason"] == "APPROVAL_REJECTED", t
    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]["status"] == "rejected"
    assert mock_api.counts() == before, (before, mock_api.counts())
    assert not sqlx("owner")("SELECT 1 FROM task_records WHERE task_id = %s", [task_id])

    olivia = sqlx("owner")("SELECT id FROM users WHERE username = 'olivia'")[0]["id"]
    decided = sqlx("owner")(
        "SELECT actor_user_id, payload FROM audit_events "
        "WHERE task_id = %s AND event_type = 'approval.decided'",
        [task_id],
    )
    assert decided and all(str(ev["actor_user_id"]) == str(olivia) for ev in decided), decided
    assert sqlx("owner")("SELECT decided_by FROM approvals WHERE id = %s", [appr["id"]])[0]["decided_by"] == olivia

    assert not sqlx("owner")("SELECT 1 FROM verification_reports WHERE task_id = %s", [task_id])
    flips = _audit(sqlx, task_id, "task.state_changed")
    assert not [ev for ev in flips if ev["payload"].get("to") == "VERIFYING"], flips


@pytest.mark.tc("TC-6.5")
def test_approve_customer_reject_job_partially_completed(
    operator_client: httpx.Client, sqlx, sp, mock_api, mock_ro
) -> None:
    task_id = _start_new(operator_client, sp)
    appr1 = _awaiting(operator_client, task_id)
    before = mock_api.counts()
    assert _decide(operator_client, appr1, "approve").status_code == 200
    appr2 = _awaiting(operator_client, task_id)
    assert appr2["id"] != appr1["id"]

    r = _decide(operator_client, appr2, "reject", reason="not this one")
    assert r.status_code == 200, r.text

    t = _get(operator_client, task_id)  # the decision transaction itself terminates the task
    assert t["status"] == "FAILED" and t["failure_reason"] == "APPROVAL_REJECTED", t
    assert t["partially_completed"] is True and len(t["created_records"]) == 1, t
    assert t["created_records"][0]["kind"] == "customer", t["created_records"]
    assert t["verification"]["available"] is False, t  # rejected run: no VERIFYING, no report

    assert not sqlx("owner")("SELECT 1 FROM task_records WHERE task_id = %s AND kind <> 'customer'", [task_id])
    after = mock_api.counts()
    assert after["customers"] == before["customers"] + 1, (before, after)
    assert after["jobs"] == before["jobs"] and after["invoices"] == before["invoices"]
    assert mock_ro("SELECT id FROM verify.customers WHERE name = 'Beta Heating'"), "customer must remain in the app"


@pytest.mark.tc("TC-6.7")
def test_reject_wakes_coroutine_and_drops_context(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    task_id = _start_new(operator_client, sp)
    appr = _awaiting(operator_client, task_id)
    mark = max((r["seq"] for r in tap.records()), default=0)

    t0 = time.monotonic()
    assert _decide(operator_client, appr, "reject", reason="stop").status_code == 200

    deadline = t0 + 2.0
    while True:
        st = sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [task_id])[0]["status"]
        dropped = [
            r
            for r in tap.records(since=mark)
            if r["method"] == "DELETE" and r["path"] == f"/v1/contexts/{task_id}"
        ]
        if dropped and st in TERMINAL:
            break
        assert time.monotonic() < deadline, f"context not dropped / not terminal within 2 s: {st}"
        time.sleep(0.05)
    assert st == "FAILED", st
    assert sqlx("owner")("SELECT failure_reason r FROM tasks WHERE id = %s", [task_id])[0]["r"] == "APPROVAL_REJECTED"

    after = tap.records(since=mark)
    assert not [r for r in after if r["method"] == "POST" and r["path"].endswith("/execute")], after
    decided_id = _audit(sqlx, task_id, "approval.decided")[-1]["id"]
    assert not [ev for ev in _audit(sqlx, task_id, "action.dispatched") if ev["id"] > decided_id], (
        "a dispatch followed the rejection"
    )


@pytest.mark.tc("TC-6.15")
def test_cancel_during_await_then_decide(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    task_id = _start_new(operator_client, sp)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()

    r = _cancel(operator_client, task_id)
    assert r.status_code == 200, r.text
    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]["status"] == "cancelled"
    assert _audit(sqlx, task_id, "approval.cancelled"), "approval.cancelled must be audited"
    assert _audit(sqlx, task_id, "task.cancel_requested")

    d = _decide(operator_client, appr, "approve")
    assert d.status_code == 409, d.text
    assert d.json()["error"]["code"] == "APPROVAL_CANCELLED", d.json()  # X-17/G-12, not TASK_NOT_AWAITING_APPROVAL

    assert _get(operator_client, task_id)["status"] == "CANCELLED"
    assert mock_api.counts() == before, "the action never runs"
    assert not sqlx("owner")("SELECT 1 FROM task_records WHERE task_id = %s", [task_id])


@pytest.mark.tc("TC-6.16")
def test_wrong_payload_hash_refused_without_failure(operator_client: httpx.Client, sqlx, sp) -> None:
    task_id = _start_new(operator_client, sp)
    appr = _awaiting(operator_client, task_id)

    bad = dict(appr, payload_hash="0" * 64)
    r = _decide(operator_client, bad, "approve")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APPROVAL_HASH_MISMATCH", r.json()

    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]["status"] == "pending"
    t = _get(operator_client, task_id)
    assert t["status"] == "AWAITING_APPROVAL", t
    assert sqlx("owner")("SELECT failure_reason r FROM tasks WHERE id = %s", [task_id])[0]["r"] is None
    invalid = _audit(sqlx, task_id, "approval.invalid_attempt")
    assert invalid and "hash_mismatch" in json.dumps(invalid[-1]["payload"], default=str).lower(), invalid

    assert _decide(operator_client, dict(appr, payload_hash=appr["payload_hash"]), "approve").status_code == 200
    _cancel(operator_client, task_id)


@pytest.mark.tc("TC-6.25")
@pytest.mark.sec
def test_credential_fill_shows_ref_never_secret(operator_client: httpx.Client, sqlx, sp, canaries) -> None:
    pw = [c for c in canaries if c.name == "mock_app_password"][0]
    task_id = _start_new(operator_client, sp)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    # every stored surface for this task, straight from the DB, plus the two API views the operator sees
    blobs: list[str] = []
    for table, cols, key in (
        ("tasks", "id, instruction, params, limits, metrics, created_records, plan_state, summary_display", "id"),
        ("task_steps", "seq, proposed_action", "task_id"),
        ("approvals", "id, summary, payload", "task_id"),
        ("audit_events", "event_type, payload", "task_id"),
        ("model_calls", "purpose, request_redacted", "task_id"),
    ):
        for row in sqlx("owner")(f"SELECT {cols} FROM {table} WHERE {key} = %s", [task_id]):
            blobs.append(json.dumps({k: str(v) for k, v in row.items()}, default=str))
    blobs.append(operator_client.get(f"/api/tasks/{task_id}").text)
    blobs.append(operator_client.get("/api/approvals", params={"task_id": task_id}).text)

    joined = "\n".join(blobs)
    for c in (pw,):
        for label, needle in c.forms().items():
            assert needle not in joined.encode(), (c.name, label)
    assert pw.value not in joined

    # the ref NAME is the visible spelling: the login fill carries value_ref=mock_app_password ...
    steps = sqlx("owner")(
        "SELECT proposed_action FROM task_steps WHERE task_id = %s AND seq IN "
        "(SELECT seq FROM task_steps WHERE task_id = %s AND proposed_action->>'type' = 'fill')",
        [task_id, task_id],
    )
    fills = [r["proposed_action"] for r in steps]
    assert any("mock_app_password" in json.dumps(f, default=str) for f in fills), fills
    # ... the mock app's login form is the credential page, so no approval payload can ever quote it
    for row in sqlx("owner")("SELECT payload FROM approvals WHERE task_id = %s", [task_id]):
        payload = row["payload"] if isinstance(row["payload"], str) else json.dumps(row["payload"])
        assert "password" not in payload.lower(), payload[:400]
