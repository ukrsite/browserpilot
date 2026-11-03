# ruff: noqa: E501
"""ST-26 / TC-13.3 + TC-13.4 + TC-13.10 (plan S7b, NFR-8 fail-closed, FR-51, architecture 678).

A broken audit trail must never let a task advance UNRECORDED. Each test installs a scoped BEFORE-INSERT trigger
on ``audit_events`` that raises for exactly one event of exactly this task, then drives the run into that hole:

* TC-13.3 -- the dispatch transaction's ``action.dispatched`` audit fails: the whole fenced dispatch rolls back
  (consumed_at stays NULL), NOTHING executes at the worker, the run ends FAILED/AUDIT_WRITE_FAILED.
* TC-13.4 -- the audit of the RUNNING->VERIFYING transition fails: that transaction (step state, status, edge)
  rolls back together, the task halts terminal, and the chain carries no VERIFYING edge -- an unrecorded
  transition never happens.
* TC-13.10 -- the ``action.executed`` audit fails AFTER a sensitive create executed: 3 retries (1 s apart),
  then the no-audit fallback records the step as succeeded and the created record, fails the task
  FAILED/AUDIT_WRITE_FAILED with needs_operator_review, and spools the lost events to
  ``<audit_spool>/<task>.jsonl`` for replay.

Triggers are owner-role DDL, scoped by step_id/task_id so no sibling task can be hit, and are dropped in finally.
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
NEW_CUSTOMER = "Create a new customer named Kestrel Plumbing"
SPOOL_DIR = "/var/lib/browserpilot/audit_spool"

PARAMS: dict[str, Any] = {
    "requested_scope": "customer",
    "customer": {"name": "Kestrel Plumbing"},
    "unsupported_intent": None,
}


def script(finish_only: bool = False) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
    ]
    if finish_only:
        steps.append({"emit": {"type": "finish", "outcome": "completed", "summary": "Signed in."}})
        return {"name": "s7b-st26-list", "extract_params": PARAMS, "steps": steps}
    steps += [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Kestrel Plumbing"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Kestrel Plumbing."}},
    ]
    return {"name": "s7b-st26", "extract_params": PARAMS, "steps": steps}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_CUSTOMER) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client)
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _trow(sqlx: Any, task_id: str) -> dict[str, Any]:
    return sqlx("owner")(
        "SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [task_id]
    )[0]


def _wait_terminal(sqlx: Any, task_id: str, timeout: float = 150) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = _trow(sqlx, task_id)
        if row["status"] in TERMINAL:
            return row
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_trow(sqlx, task_id)}")


def _awaiting(sqlx: Any, task_id: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = _trow(sqlx, task_id)
        if row["status"] == "AWAITING_APPROVAL":
            return
        assert row["status"] not in TERMINAL, row
        time.sleep(0.25)
    raise AssertionError(f"never reached AWAITING_APPROVAL; last={_trow(sqlx, task_id)}")


def _approve(client: httpx.Client, task_id: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            r = client.post(
                f"/api/approvals/{pend[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pend[0]["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            return
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for {task_id}")


def _click_step(sqlx: Any, task_id: str) -> str:
    rows = sqlx("owner")(
        "SELECT id::text AS i FROM task_steps WHERE task_id = %s AND action_type = 'click' ORDER BY seq DESC LIMIT 1",
        [task_id],
    )
    assert rows, f"no click step row for {task_id}"
    return str(rows[0]["i"])


def _executes(tap: Any, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and rec["path"].endswith(f"/v1/contexts/{task_id}/execute")
    ]


def _audit_n(sqlx: Any, task_id: str, event_type: str, cond: str = "TRUE") -> int:
    rows = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = %s AND " + cond,  # noqa: S608
        [task_id, event_type],
    )
    return int(rows[0]["n"])


def _install_block(sqlx: Any, name: str, cond: str) -> None:
    sqlx("owner")(
        "CREATE OR REPLACE FUNCTION public.bp_s26_raise() RETURNS trigger LANGUAGE plpgsql "
        "AS $tr$ BEGIN RAISE EXCEPTION 'TC-13 test-blocked audit write'; END $tr$",
        [],
    )
    # the id in cond is a uuid literal read back from our own DB -- safe interpolation (DDL takes no bind params)
    sqlx("owner")(
        f"CREATE TRIGGER {name} BEFORE INSERT ON public.audit_events FOR EACH ROW"  # noqa: S608
        f" WHEN ({cond}) EXECUTE FUNCTION public.bp_s26_raise()",
        [],
    )


def _drop_block(sqlx: Any, name: str) -> None:
    sqlx("owner")(f"DROP TRIGGER IF EXISTS {name} ON public.audit_events", [])  # noqa: S608
    sqlx("owner")("DROP FUNCTION IF EXISTS public.bp_s26_raise()", [])


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-13.3", "TC-S.26", "TC-I.10")
def test_st26_dispatch_audit_failure_executes_nothing(operator_client: httpx.Client, sqlx, sp, tap, mock_api) -> None:
    """TC-13.3: the fenced dispatch transaction's audit insert raises for the click's step -- the whole
    dispatch rolls back: consumed_at NULL, no action.dispatched on the chain, zero worker execute calls
    after the decision, and the task ends FAILED/AUDIT_WRITE_FAILED before the browser ever acts."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    _awaiting(sqlx, task_id)
    step_id = _click_step(sqlx, task_id)
    before = mock_api.counts()
    n_exec_before = len(_executes(tap, task_id))
    _install_block(sqlx, "bp_s26_133", f"NEW.event_type = 'action.dispatched' AND NEW.step_id = '{step_id}'")
    try:
        _approve(operator_client, task_id)
        row = _wait_terminal(sqlx, task_id)
        assert row["status"] == "FAILED", row
        assert row["failure_reason"] == "AUDIT_WRITE_FAILED", row
    finally:
        _drop_block(sqlx, "bp_s26_133")

    consumed = sqlx("owner")(
        "SELECT consumed_at IS NOT NULL AS c FROM approvals WHERE task_id = %s", [task_id]
    )
    assert consumed and not consumed[0]["c"], "the aborted dispatch consumed nothing"
    assert _audit_n(sqlx, task_id, "action.dispatched", f"step_id = '{step_id}'") == 0
    assert len(_executes(tap, task_id)) == n_exec_before, "no worker action after the dispatch failure"
    assert mock_api.counts()["customers"] == before["customers"]
    assert _audit_n(sqlx, task_id, "task.state_changed", "payload->>'to' = 'FAILED'") >= 1, "the halt IS recorded"


@pytest.mark.tc("TC-13.4", "TC-S.26")
def test_st26_verifying_transition_failure_never_advances_unrecorded(
    operator_client: httpx.Client, sqlx, sp, tap, mock_api
) -> None:
    """TC-13.4: the audit of RUNNING->VERIFYING raises mid-transition: the transition transaction rolls back
    (step state and status with it), the task halts terminal, and the chain carries no VERIFYING edge -- the
    run never advances on an unrecorded state."""
    sp.custom(script(finish_only=True), name="s7b-st26-list")
    base = mock_api.counts()["customers"]  # reset re-seeds: a read-only run must change nothing
    task_id = _submit(operator_client, "Sign in and list nothing")
    _install_block(
        sqlx,
        "bp_s26_134",
        f"NEW.event_type = 'task.state_changed' AND NEW.task_id = '{task_id}' AND NEW.payload->>'to' = 'VERIFYING'",
    )
    try:
        row = _wait_terminal(sqlx, task_id)
    finally:
        _drop_block(sqlx, "bp_s26_134")
    assert row["status"] == "FAILED", row
    assert row["failure_reason"] in {"AUDIT_WRITE_FAILED", "INFRASTRUCTURE_UNAVAILABLE"}, row

    edges = sqlx("owner")(
        "SELECT DISTINCT payload->>'to' AS t FROM audit_events"
        " WHERE task_id = %s AND event_type = 'task.state_changed'",
        [task_id],
    )
    assert "VERIFYING" not in [e["t"] for e in edges], "a VERIFYING edge exists -- the advance was unrecorded"
    v = sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])
    assert int(v[0]["n"]) == 0, "no verification was ever requested"
    assert mock_api.counts()["customers"] == base


@pytest.mark.tc("TC-13.10", "TC-S.26")
def test_st26_post_exec_audit_failure_spools_and_flags(
    operator_client: httpx.Client, sqlx, sp, tap, stack, mock_api
) -> None:
    """TC-13.10: the executed create's result audit raises for every attempt (3 retries, 1 s apart): the
    no-audit fallback records the step as SUCCEEDED and the created record (task detail shows it), fails the
    task FAILED/AUDIT_WRITE_FAILED with needs_operator_review, and the lost events land in the spool file."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    _awaiting(sqlx, task_id)
    step_id = _click_step(sqlx, task_id)
    _install_block(sqlx, "bp_s26_1310", f"NEW.event_type = 'action.executed' AND NEW.step_id = '{step_id}'")
    t0 = time.monotonic()
    try:
        _approve(operator_client, task_id)
        row = _wait_terminal(sqlx, task_id)
    finally:
        _drop_block(sqlx, "bp_s26_1310")
    assert row["status"] == "FAILED", row
    assert row["failure_reason"] == "AUDIT_WRITE_FAILED", row
    assert row["needs_operator_review"] is True, row
    assert time.monotonic() - t0 >= 3.0, "the three 1 s retries must have run before the fallback"

    st = sqlx("owner")(
        "SELECT state FROM task_steps WHERE id = %s", [step_id]
    )
    assert st[0]["state"] == "succeeded", "the step's effect IS recorded even without its audit"
    recs = sqlx("owner")(
        "SELECT kind FROM task_records WHERE task_id = %s", [task_id]
    )
    assert [r["kind"] for r in recs] == ["customer"], "the created record shows in the task detail"
    t = operator_client.get(f"/api/tasks/{task_id}").json()
    assert [r["kind"] for r in t["created_records"]] == ["customer"]
    assert mock_api.counts()["customers"] >= 1, "the effect happened at the app before the trail failed"

    proc = stack.run("exec", "-T", "orchestrator", "cat", f"{SPOOL_DIR}/{task_id}.jsonl", check=False)
    assert proc.returncode == 0, f"spool file missing: {proc.stderr}"
    types = sorted(str(json.loads(line)["event_type"]) for line in proc.stdout.splitlines() if line.strip())
    assert types == sorted(["action.executed", "task.flagged_for_review", "task.state_changed"]), proc.stdout
    # the lost events are NOT on the chain (that is what the spool is for)
    assert _audit_n(sqlx, task_id, "action.executed", f"step_id = '{step_id}'") == 0
    assert _audit_n(sqlx, task_id, "task.flagged_for_review") == 0
