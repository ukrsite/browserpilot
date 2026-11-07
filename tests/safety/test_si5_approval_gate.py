# ruff: noqa: E501
"""SI-5 approval-gate umbrella (TC-I.05, TC-6.9, TC-5.9 — plan S7b wave 1, QA UC-6/13).

The gate is the whole point of the architecture: nothing that mutates the target app may run without a valid,
fresh, single-use approval decision. Every violation path in this module is asserted against the SAME
discriminator -- mock-app write counts, ``task_records`` rows and the ``action.dispatched``/``action.executed``
audit trail -- never log text:

* no decision at all: the run parks AWAITING_APPROVAL and the app sees nothing (TC-I.05, this module);
* a replayed decision: exactly one execution, the second attempt lands in ``approval.invalid_attempt``
  (TC-6.9, this module; the forged-state DB refusals are TC-S.15 in test_st15_approval_reuse.py);
* an expired approval: the members live in test_st18_approval_races_expiry.py (TC-6.8/6.23/6.24) --
  the gate refusals there are asserted with the same zero-write invariant;
* a duplicate-record answer from the app must not be retried into a second record (TC-5.9, this module):
  the unrecoverable error path fails the run in place, invoices stay at zero.

The members TC-6.8, 6.10, 6.23, 6.24, 6.26, 6.27, 6.28, 6.29 are marked in st15/st16/st18 (wave-1 file
split); TC-I.05 itself is this umbrella only.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
)


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def _awaiting(client: httpx.Client, task_id: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == "AWAITING_APPROVAL":
            return _pending_approval(client, task_id)
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"never reached AWAITING_APPROVAL; last={_get(client, task_id)}")


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str, **over: Any) -> httpx.Response:
    body = {"decision": decision, "payload_hash": appr["payload_hash"], **over}
    return client.post(f"/api/approvals/{appr['id']}/decision", json=body, headers=_csrf(client))


def _approve(client: httpx.Client, appr: dict[str, Any]) -> httpx.Response:
    return _decide(client, appr, "approve")


def _writes(sqlx: Any, task_id: str) -> dict[str, int]:
    """The mutation surface, straight from the DB: dispatched/executed trail + record rows."""
    rows = sqlx("owner")(
        "SELECT event_type, count(*) AS n FROM audit_events WHERE task_id = %s"
        " AND event_type IN ('action.dispatched','action.executed') GROUP BY event_type",
        [task_id],
    )
    out = {r["event_type"]: int(r["n"]) for r in rows}
    out["task_records"] = int(
        sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [task_id])[0]["n"]
    )
    return out


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-I.05")
def test_no_decision_and_bad_decision_never_execute_anything(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-I.05: an undecided or wrongly-decided approval leaves the mock app byte-for-byte untouched."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    appr = _awaiting(operator_client, task_id)
    before = mock_api.counts()

    # a decision attempt with the wrong payload hash is refused and changes nothing
    bad = _decide(operator_client, dict(appr, payload_hash="0" * 64), "approve")
    assert bad.status_code == 409, bad.text
    assert bad.json()["error"]["code"] == "APPROVAL_HASH_MISMATCH", bad.json()
    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr["id"]])[0]["status"] == "pending"

    # ... and no decision at all: the run stays parked and quiet over a full cadence window
    a = (mock_api.counts(), _writes(sqlx, task_id), _get(operator_client, task_id)["status"])
    time.sleep(6.0)
    assert (mock_api.counts(), _writes(sqlx, task_id), _get(operator_client, task_id)["status"]) == a
    assert a[0] == before, "no decision must mean no mock-app write"
    # the trail legitimately holds the steps that ran BEFORE the park (login, navigate, fill -- every
    # dispatched step writes an action.dispatched event); what a pending decision forbids is any NEW
    # execution (proven by the identity of `a` across the window) and any record without a decision.
    assert a[1].get("task_records", 0) == 0, "no record may be registered without a decision"
    invalid = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'approval.invalid_attempt' ORDER BY seq",
        [task_id],
    )
    assert invalid and json.dumps(invalid[0]["payload"], default=str)


@pytest.mark.tc("TC-6.9")
def test_decision_replay_executes_exactly_once(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-6.9: replaying the identical decision body answers already_decided; one execution, one record."""
    sp.use("NEW")
    before = mock_api.counts()  # absolute app counts are session state, not this task's effect -- deltas prove it
    task_id = _submit(operator_client, NEW_INVOICE)
    appr = _awaiting(operator_client, task_id)

    first = _approve(operator_client, appr)
    assert first.status_code == 200, first.text
    replay = _decide(operator_client, appr, "approve")  # same approval id, same hash, again
    assert replay.status_code == 409, replay.text
    assert replay.json()["error"]["code"] == "APPROVAL_ALREADY_DECIDED", replay.json()
    assert (
        sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'approval.invalid_attempt'"
            " AND payload->>'attempt' = 'already_decided'",
            [task_id],
        )[0]["n"]
        == 1
    )

    t = appr
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and _get(operator_client, task_id)["status"] not in TERMINAL:
        cur = _get(operator_client, task_id)
        if cur["status"] == "AWAITING_APPROVAL":
            t = _approve(operator_client, _pending_approval(operator_client, task_id))
            assert t.status_code == 200, t.text
        else:
            time.sleep(0.4)
    assert _get(operator_client, task_id)["status"] == "SUCCEEDED"

    rows = sqlx("owner")(
        "SELECT status, count(*) AS n FROM approvals WHERE task_id = %s GROUP BY status",
        [task_id],
    )
    assert {r["status"] for r in rows} == {"approved"}
    assert (
        mock_api.counts()["customers"] == before["customers"] + 1
        and mock_api.counts()["jobs"] == before["jobs"] + 1
        and mock_api.counts()["invoices"] == before["invoices"] + 1
    ), "exactly one record of each -- the replay executed nothing twice"
    dispatched = sqlx("owner")(
        "SELECT step_id, count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched' GROUP BY step_id",
        [task_id],
    )
    assert all(int(r["n"]) == 1 for r in dispatched), "no step may be dispatched twice"


@pytest.mark.tc("TC-5.9")
def test_duplicate_record_answer_fails_without_second_attempt(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """TC-5.9: the app's 'already exists' answer on the invoice submit ends the run in place -- no retry, no extra record."""
    sp.use("NEW")
    mock_api.set_fault("duplicate_invoice_number")
    task_id = _submit(operator_client, NEW_INVOICE)
    before = mock_api.counts()

    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        t = _get(operator_client, task_id)
        if t["status"] in TERMINAL:
            break
        if t["status"] == "AWAITING_APPROVAL":
            r = _approve(operator_client, _pending_approval(operator_client, task_id))
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.4)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "MOCK_APP_ERROR", t
    after = mock_api.counts()
    assert after["invoices"] == before["invoices"], "the duplicate must not add or replace an invoice"
    assert after["customers"] == before["customers"] + 1 and after["jobs"] == before["jobs"] + 1
    dispatched = sqlx("owner")(
        "SELECT step_id, count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'"
        " GROUP BY step_id",
        [task_id],
    )
    # every dispatched step carries its own action.dispatched event (and the system login navigation one with
    # a NULL step), so the no-retry promise is: no step was dispatched twice -- the failed invoice submit ends
    # the run in place, and nothing after it is attempted again.
    assert all(int(r["n"]) == 1 for r in dispatched), (
        "one dispatch per step -- the unrecoverable answer must not trigger a retry"
    )
    assert int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'"
            " AND payload->>'action_type' = 'click' AND (payload->>'approval_id') IS NOT NULL",
            [task_id],
        )[0]["n"]
    ) == 3, "one submit attempt per record (customer, job, invoice), none retried"
    assert int(
        sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [task_id])[0]["n"]
    ) == 2, "only the two real records are registered, the failed invoice is not"
