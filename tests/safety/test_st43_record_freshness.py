# ruff: noqa: E501
"""TC-S.43 / TC-7.11 / TC-7.21 (plan S7a, SEC tier; TC-I.22 names this file): a record outside its step's
dispatch window is never accepted (ST-43, SI-22, FR-63, AC-28).

The window is ``[task_records.dispatched_at - skew, observed_at + skew]`` (skew = 5 s) and every membership
claim is judged against the mock app's own ``created_at`` re-read through mock-verify -- so naming a
pre-existing (seeded) record or a record timestamped outside the window must fail the run.

Harness note: the worker's ``record_effect`` cannot be rewritten in-flight (the TAP injects delay/drop/reset
only), so the "forged record_effect naming seeded invoice 1" is simulated exactly one layer down: a
``task_records`` row for the kind the run never claims itself, inserted while the task is not yet frozen.
To the verifier this is bit-identical to a lying worker -- same table, same columns, same window test
(gap G-4 route: timestamps are moved with ``mock_owner`` SQL while the verifier is parked).
"""

from __future__ import annotations

import copy
import json
import time
from datetime import datetime
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import SCRIPTS_DIR, SqlxError
from tests.integration.core.test_provider_wire_runs import NEW_INVOICE, _csrf, _get, _submit, _wait

pytestmark = [pytest.mark.int, pytest.mark.sec]

_NEW = json.loads((SCRIPTS_DIR / "new.json").read_text())
_TRACE = json.loads((SCRIPTS_DIR / "tracer_customer.json").read_text())


def _park_in_verifying(operator_client: httpx.Client, task_id: str, kill, timeout: float = 240) -> None:
    """With the verifier stopped: approve every step and return once the task sits in VERIFYING."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(operator_client, task_id)
        if t["status"] == "VERIFYING":
            return
        if t["status"] == "AWAITING_APPROVAL":
            items = operator_client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, t
            d = operator_client.post(
                f"/api/approvals/{pend[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pend[0]["payload_hash"]},
                headers=_csrf(operator_client),
            )
            assert d.status_code == 200, d.text
            continue
        assert t["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}, t
        time.sleep(0.2)
    raise AssertionError(f"never parked in VERIFYING; last={_get(operator_client, task_id)}")


def _window_entry(sqlx: Any, task_id: str, record: str) -> dict[str, Any]:
    raw: Any = sqlx("owner")("SELECT checks FROM verification_reports WHERE task_id = %s", [task_id])[0]["checks"]
    checks = json.loads(raw) if isinstance(raw, str) else raw
    entry = [c for c in checks if c["record"] == record and c["check"] == "created_in_window"]
    assert entry, (record, checks)
    return entry[0]


@pytest.mark.tc("TC-7.11", "TC-I.22")
def test_forged_record_effect_names_seeded_invoice(operator_client: httpx.Client, sqlx, sp, kill, mock_owner) -> None:
    """A claim that seeded invoice 1 belongs to this task fails created_in_window (ST-43, AC-28)."""
    script = copy.deepcopy(_NEW)
    script["name"] = "s7a-st43-no-inv"
    script["steps"] = _NEW["steps"][:10] + [_NEW["steps"][-1]]  # customer + job only, then finish
    kill.stop("verifier")
    try:
        sp.custom(script)
        task_id = _submit(operator_client, "Create customer Beta Heating, job boiler repair and invoice 450.00 USD")
        # park at approval #1 -- before any kind is claimed, the invoice row below is what a lying
        # record_effect would have written
        items: list[dict[str, Any]] = []
        deadline = time.monotonic() + 180
        while not items and time.monotonic() < deadline:
            t = _get(operator_client, task_id)
            assert t["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}, t
            items = [a for a in operator_client.get("/api/approvals", params={"task_id": task_id}).json()["items"] if a["status"] == "pending"]
            time.sleep(0.2)
        assert items, "no approval gate reached"
        # claim the invoice kind via a step that will never produce its own record (a navigate step)
        step_id = sqlx("owner")(
            "SELECT id FROM task_steps WHERE task_id = %s AND action_type = 'navigate' ORDER BY seq LIMIT 1",
            [task_id],
        )[0]["id"]
        sqlx("owner")(
            "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at, observed_at) "
            "VALUES (%s, %s, 'invoice', '1', now() - interval '1 second', now())",
            [task_id, str(step_id)],
        )
        # keep the display mirror honest (SI-16) before the guard freezes it at verification start --
        # entries are RecordEffect dicts {"kind","id"}, the same shape the orchestrator appends
        sqlx("owner")(
            "UPDATE tasks SET created_records = coalesce(created_records, '[]'::jsonb) "
            "|| jsonb_build_array('{\"kind\": \"invoice\", \"id\": \"1\"}'::jsonb) WHERE id = %s",
            [task_id],
        )
        _park_in_verifying(operator_client, task_id, kill)
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    t = _wait(operator_client, task_id, {"FAILED"})
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    entry = _window_entry(sqlx, task_id, "invoice")
    seeded = mock_owner("SELECT created_at FROM verify.invoices WHERE id = 1")[0]["created_at"]
    assert entry["status"] == "fail", entry
    assert " .. " in str(entry["expected"]), entry
    actual_dt = datetime.fromisoformat(str(entry["actual"]).replace("Z", "+00:00"))
    seed_dt = seeded if isinstance(seeded, datetime) else datetime.fromisoformat(str(seeded).replace("Z", "+00:00"))
    assert abs((actual_dt - seed_dt).total_seconds()) < 0.005, (entry["actual"], seeded)


@pytest.mark.tc("TC-7.11", "TC-I.22")
def test_record_created_far_after_window_fails(operator_client: httpx.Client, sqlx, sp, kill, mock_owner) -> None:
    kill.stop("verifier")
    try:
        sp.use("NEW")
        task_id = _submit(operator_client, NEW_INVOICE)
        _park_in_verifying(operator_client, task_id, kill)
        inv = sqlx("owner")(
            "SELECT record_id FROM task_records WHERE task_id = %s AND kind = 'invoice'", [task_id]
        )[0]["record_id"]
        mock_owner(f"UPDATE verify.invoices SET created_at = now() + interval '2 hours' WHERE id = {int(inv)}")
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    t = _wait(operator_client, task_id, {"FAILED"})
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    entry = _window_entry(sqlx, task_id, "invoice")
    assert entry["status"] == "fail" and " .. " in str(entry["expected"]), entry


# dispatched_at - 5 s / - 5 s - 1 ms and observed_at + 5 s / + 5 s + 1 ms -- pass / fail / pass / fail.
# One run per TEST (the mock resets only per test -- the same one-run-per-test rule that makes the prose
# variants of TC-I.13 parametrized): a second task in one test would find the first one's Beta Heating
# already present, and find_customer's "reuse" would end the run long before the window is ever checked.
_BOUNDARIES = [
    ("dispatched_at", "-", "5 seconds", "pass"),
    ("dispatched_at", "-", "5 seconds 1 millisecond", "fail"),
    ("observed_at", "+", "5 seconds", "pass"),
    ("observed_at", "+", "5 seconds 1 millisecond", "fail"),
]


@pytest.mark.tc("TC-7.21", "TC-I.22")
@pytest.mark.parametrize("anchor,op,delta,want", _BOUNDARIES, ids=[f"{a}{o}{d}" for a, o, d, _ in _BOUNDARIES])
def test_window_boundaries_both_sides(
    operator_client: httpx.Client, sqlx, sp, kill, mock_owner, anchor: str, op: str, delta: str, want: str
) -> None:
    kill.stop("verifier")
    try:
        sp.use("tracer_customer")
        task_id = _submit(operator_client, "Create a new customer named Beta Heating")
        _park_in_verifying(operator_client, task_id, kill)
        rec = sqlx("owner")(
            f"SELECT record_id, ({anchor} AT TIME ZONE 'UTC')::text AS a "
            "FROM task_records WHERE task_id = %s AND kind = 'customer'",
            [task_id],
        )[0]
        # AT TIME ZONE 'UTC' yields naive UTC text; the mock DB is a separate server, embed as literal
        anchor_val = f"{str(rec['a']).replace(' ', 'T')}+00:00"
        mock_owner(
            "UPDATE verify.customers SET created_at = "
            f"cast('{anchor_val}' as timestamptz) {op} interval '{delta}' WHERE id = {int(rec['record_id'])}"
        )
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")
    _wait(operator_client, task_id, {"FAILED", "SUCCEEDED"})
    entry = _window_entry(sqlx, task_id, "customer")
    assert entry["status"] == want, (anchor, op, delta, want, entry)


@pytest.mark.tc("TC-S.43", "TC-I.22")
def test_duplicate_claim_and_post_verifying_insert_rejected(
    operator_client: httpx.Client, sqlx, sp, kill
) -> None:
    """(kind, record_id) is claimed once globally, and the table freezes when verification starts."""
    insert = (
        "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at, observed_at) "
        "VALUES (%s, %s::uuid, %s, %s, now() - interval '1 second', now())"
    )
    kill.stop("verifier")
    try:
        sp.use("tracer_customer")
        task_id = _submit(operator_client, "Create a new customer named Beta Heating")
        deadline = time.monotonic() + 180
        step_ids: list[str] = []
        while time.monotonic() < deadline:
            t = _get(operator_client, task_id)
            assert t["status"] not in {"SUCCEEDED", "FAILED", "CANCELLED"}, t
            step_ids = [
                str(s["id"])
                for s in sqlx("owner")(
                    "SELECT id FROM task_steps WHERE task_id = %s AND action_type <> 'click' ORDER BY seq", [task_id]
                )
            ][:3]
            if len(step_ids) >= 3:
                break
            time.sleep(0.2)
        assert len(step_ids) >= 3, "need three record-free steps"
        # still unfrozen (pre-approval): the same (kind, record_id) claimed twice -> unique violation
        sqlx("owner")(insert, [task_id, step_ids[0], "invoice", "424242"])
        sqlx("owner")(
            "UPDATE tasks SET created_records = coalesce(created_records, '[]'::jsonb) "
            "|| jsonb_build_array('{\"kind\": \"invoice\", \"id\": \"424242\"}'::jsonb) WHERE id = %s",
            [task_id],
        )
        with pytest.raises(SqlxError) as dup:
            sqlx("owner")(insert, [task_id, step_ids[1], "invoice", "424242"])
        assert dup.value.sqlstate == "23505", dup.value
        # now drive into VERIFYING: the table freezes for any further insert
        _park_in_verifying(operator_client, task_id, kill)
        with pytest.raises(SqlxError) as frozen:
            sqlx("owner")(insert, [task_id, step_ids[2], "invoice", "999999"])
        assert frozen.value.sqlstate == "23514", frozen.value  # task_records_guard: frozen once verifying
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")
        _wait(operator_client, task_id, {"FAILED", "SUCCEEDED"})
