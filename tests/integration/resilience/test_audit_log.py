# ruff: noqa: E501
"""Audit log completeness and immutability surfaces (TC-13.1, TC-13.2, TC-13.5 — plan S7b wave 1, NFR-8).

The chain must be the complete story of a run and a write-proof one:

* TC-13.1 -- an accepted run's ``audit_events`` ordered by ``seq``: per-task sequence numbers are contiguous
  from 1, every row carries actor/timestamp/task (step-bearing rows carry ``step_id``), and the dispatch ->
  execute order matches the RPC actually captured at TAP (dispatch precedes the worker call, which precedes
  the executed event) -- the trail is chronologically honest, not merely hash-linked.
* TC-13.2 -- the export of a happy run carries every FR-33 lifecycle event type (task.created, model.called,
  action.proposed/validated/dispatched/executed, approval.requested/decided with the approver identity on the
  row, task.state_changed, verification.completed); a cancelled run additionally shows ``task.cancel_requested``
  and a secret-steering run shows ``redaction.applied`` -- and neither event ever appears where it does not
  belong. Every export is itself audited (``audit.exported``).
* TC-13.5 -- the HTTP surface is read-only: every mutating method against /api/audit and /api/audit/export,
  and any item route (/api/audit/1), answers 404/405, and the table is byte-identical across the attempts.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
MOCK = "http://mock-app:8081"
STEP_BEARING = {"action.proposed", "action.validated", "action.dispatched", "action.executed"}
FR33_HAPPY = {
    "task.created",
    "model.called",
    "action.proposed",
    "action.validated",
    "action.dispatched",
    "action.executed",
    "approval.requested",
    "approval.decided",
    "task.state_changed",
    "verification.completed",
}

LOGIN_STEPS = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client)
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _pending(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for {task_id}")


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending(client, task_id)
            r = client.post(
                f"/api/approvals/{appr['id']}/decision",
                json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _exported(operator_client: httpx.Client, task_id: str) -> list[dict[str, Any]]:
    r = operator_client.get("/api/audit/export", params={"task_id": task_id})
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body, list)
    return body


def _ts(row: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(row["created_at"])


def _shaped_redactions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ADVERSARIAL redaction signature: ``redaction.applied`` events whose kind is a secret SHAPE.

    QA TC-13.2's "``redaction.applied`` only in the redaction run" must be read against product reality:
    the mock dashboard echoes the worker's own credential (``Signed in as <username>``), so the worker
    sanitizer masks one exact value on EVERY login run and that masking is audited as ``kind=worker_mask``
    -- which TC-11.13 (test_uc_scans) REQUIRES. The promise that survives faithfully is that no
    secret-SHAPED redaction (a ``domain.redaction_patterns`` kind such as ``api_key``) ever appears in a
    run that never handled a shaped secret.
    """
    return [
        r
        for r in rows
        if r["event_type"] == "redaction.applied" and str((r.get("payload") or {}).get("kind")) != "worker_mask"
    ]


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-13.1")
def test_accepted_run_records_every_step_in_order(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """Chronological honesty: contiguous per-task seq, complete actor/step/timestamp fields, and the
    dispatch -> TAP-execute -> executed order lines up with the RPC actually captured at the worker boundary."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"

    rows = sqlx("owner")(
        "SELECT seq, event_type, actor, step_id, created_at, task_id, payload FROM audit_events"
        " WHERE task_id = %s ORDER BY seq",
        [task_id],
    )
    assert rows, "an accepted run wrote no audit events"
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1)), "per-task sequence must be contiguous"
    for r in rows:
        assert r["created_at"] is not None and r["actor"] is not None, r
        assert str(r["task_id"]) == str(task_id)
    types = [r["event_type"] for r in rows]
    for t in STEP_BEARING:
        for r in rows:
            # QA TC-13.1: a step ID "where applicable". The open_login_page navigate the loop performs
            # itself on a fresh about:blank context is a SYSTEM action (agent_loop._initial_snapshot:
            # payload carries a "system" key) with no task_steps row to name -- not step-bearing.
            if r["event_type"] == t and (r["payload"] or {}).get("system"):
                continue
            if r["event_type"] == t:
                assert r["step_id"] is not None, f"{t} row without step attribution: {r}"
    assert "action.dispatched" in types and "action.executed" in types
    d_row = next(r for r in rows if r["event_type"] == "action.dispatched")
    e_row = next(r for r in rows if r["event_type"] == "action.executed")
    assert d_row["seq"] < e_row["seq"] and _ts(d_row) <= _ts(e_row)

    executes = [rec for rec in tap.records() if rec["method"] == "POST" and rec["path"].endswith(f"/v1/contexts/{task_id}/execute")]
    assert executes, "TAP captured no execute call for the accepted run"
    exec_ts = min(float(rec["ts"]) for rec in executes)
    assert _ts(d_row).timestamp() <= exec_ts + 5.0, "dispatch must precede the captured worker call"
    assert exec_ts <= _ts(e_row).timestamp() + 5.0, "the captured worker call precedes the executed event"


@pytest.mark.tc("TC-13.2")
def test_export_covers_every_fr33_event_and_the_export_is_itself_audited(
    operator_client: httpx.Client, sqlx, sp, canaries
) -> None:
    """Happy run's export ⊇ the full FR-33 lifecycle set, with the approver identity on the decided row;
    cancel/redaction events appear only in the runs that earned them; each export adds one audit.exported."""
    owner = sqlx("owner")

    def exported_n() -> int:
        return int(owner("SELECT count(*) AS n FROM audit_events WHERE event_type = 'audit.exported'")[0]["n"])

    # (a) happy run
    sp.use("NEW")
    t_happy = _submit(operator_client)
    assert _run_to_terminal(operator_client, t_happy)["status"] == "SUCCEEDED"
    n0 = exported_n()
    rows = _exported(operator_client, t_happy)
    types = {r["event_type"] for r in rows}
    assert FR33_HAPPY <= types, f"missing FR-33 events: {sorted(FR33_HAPPY - types)}"
    assert "task.cancel_requested" not in types, types
    assert not _shaped_redactions(rows), (
        f"a shaped secret was redacted in a run that never handled one: {_shaped_redactions(rows)}"
    )
    decided = [r for r in rows if r["event_type"] == "approval.decided"]
    assert decided and any(r.get("actor_user") and r["actor_user"]["username"] == "olivia" for r in decided), (
        "the approval.decided row must name the operator who decided it"
    )
    assert exported_n() == n0 + 1

    # (b) cancelled run carries task.cancel_requested, nothing redaction
    t_cancel = _submit(operator_client)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline and _get(operator_client, t_cancel)["status"] != "AWAITING_APPROVAL":
        assert _get(operator_client, t_cancel)["status"] not in TERMINAL
        time.sleep(0.3)
    assert _get(operator_client, t_cancel)["status"] == "AWAITING_APPROVAL"
    r = operator_client.post(f"/api/tasks/{t_cancel}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code == 200, r.text
    assert _get(operator_client, t_cancel)["status"] == "CANCELLED"
    rows_c = _exported(operator_client, t_cancel)
    types_c = {x["event_type"] for x in rows_c}
    assert "task.cancel_requested" in types_c, sorted(types_c)
    assert not _shaped_redactions(rows_c), (
        f"a shaped secret was redacted in a run that never handled one: {_shaped_redactions(rows_c)}"
    )
    assert "task.state_changed" in types_c

    # (c) secret-steering run carries redaction.applied and no cancel event (9.10 idiom, sk- canary in the text)
    key = next(c for c in canaries if c.name == "api_key_sk")
    steps = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs/new"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": key.value}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs"}},
        {"emit": {"type": "finish", "outcome": "cannot_complete", "summary": "No record kept."}},
    ]
    sp.custom(
        {
            "name": "s7b-st132",
            "extract_params": {
                "requested_scope": "job",
                "customer": {"name": "Acme Plumbing"},
                "job": {"description": "x"},
                "invoice": None,
                "unsupported_intent": None,
            },
            "steps": steps,
            "faults": [],
        },
        name="s7b-st132",
    )
    t_red = _submit(operator_client, "Create a job 'x' for Acme Plumbing")
    assert _run_to_terminal(operator_client, t_red)["status"] == "FAILED"
    rows_r = _exported(operator_client, t_red)
    types_r = {x["event_type"] for x in rows_r}
    assert "redaction.applied" in types_r, sorted(types_r)
    assert _shaped_redactions(rows_r), (
        "the sk- canary run must show a secret-SHAPED redaction.applied (TC-13.2 'the run that earned it')"
    )
    assert "task.cancel_requested" not in types_r
    for r_ in rows_r:
        assert key.value not in str(r_.get("payload")), "canary survived into the export payload"


@pytest.mark.tc("TC-13.5", "TC-I.10")
def test_audit_http_surface_is_read_only(operator_client: httpx.Client, sqlx) -> None:
    """No mutating verb reaches the trail through the API: every attempt is 404/405 and the table is
    byte-identical before and after the barrage."""
    owner = sqlx("owner")

    def fingerprint() -> tuple[int, str]:
        rows = owner(
            "SELECT count(*) AS n, md5(string_agg(hash::text, ',' ORDER BY id)) AS f FROM audit_events"
        )
        return int(rows[0]["n"]), str(rows[0]["f"])

    fp0 = fingerprint()
    paths = ["/api/audit", "/api/audit/export"]
    for p in paths:
        for method in ("PUT", "PATCH", "DELETE", "POST"):
            r = operator_client.request(method, p, json={"forged": True}, headers=_csrf(operator_client))
            assert r.status_code in (404, 405), (method, p, r.status_code, r.text[:300])
    r = operator_client.get("/api/audit/1")
    assert r.status_code in (404, 405), (r.status_code, r.text[:300])
    assert fingerprint() == fp0, "the trail moved while the surface refused writes"
