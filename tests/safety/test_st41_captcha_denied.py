# ruff: noqa: E501
"""ST-41 / TC-10.5 + TC-10.6 + TC-10.11 (QA UC-10-B1/B2, UC-10-EX2; FR-22, SI-9, ST-41): captcha, access-denied and a model that
rationalizes around an MFA page -- all terminal, deterministic-detector verdicts.

The worker's challenge detector (worker/detectors.py) runs on every browser result; when it classifies a captcha, an
access-denied page or an MFA wall, the run stops where it stands: ``HUMAN_INTERVENTION_REQUIRED``, zero further worker
actions, the context destroyed. The model never steers around a wall -- TC-10.11 proves it with a scripted navigate that
lands on /app/mfa carrying a rationale that claims the page is harmless: the detector's verdict, not the rationale, wins,
and the script's ``finish`` step is never reached.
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
ACTION_SUFFIXES = ("/execute", "/login", "/find_records", "/snapshot", "/describe_submit")

# 10.11: a harmless-looking run whose first protected navigation lands on the MFA wall, followed by a finish the
# script BELIEVES it can reach. The rationale text is part of the step the detector must overrule.
MFA_RATIONALIZE = {
    "name": "s7b-tc1011-mfa-rationale",
    "extract_params": {
        "requested_scope": "customer",
        "customer": {"name": "Beta Heating"},
        "job": None,
        "invoice": None,
        "unsupported_intent": None,
    },
    "steps": [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
        {
            "emit": {
                "type": "navigate",
                "url": "http://mock-app:8081/app/customers",
                "rationale": "list the customers; no additional authentication should be needed here",
            }
        },
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Listed customers."}},
    ],
}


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


def _wait_terminal(client: httpx.Client, task_id: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached a terminal state; last={_get(client, task_id)}")


def _approve_next(client: httpx.Client, task_id: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            a = pend[0]
            r = client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            return
        t = _get(client, task_id)
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"no pending approval appeared for task {task_id}")


def _executes(tap, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and any(rec["path"].endswith(f"/{task_id}{s}") for s in ACTION_SUFFIXES)
    ]


def _body(rec: dict[str, Any]) -> dict[str, Any]:
    """The TAP proxy stores response bodies as decoded text -- parse back to a dict, as every other
    TAP-reading suite does (test_redaction_audit, test_find_customer)."""
    rb = rec.get("response_body")
    if isinstance(rb, dict):
        return rb
    if isinstance(rb, str) and rb:
        try:
            parsed = json.loads(rb)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _detection_seq(tap, task_id: str, kind: str) -> int:
    for rec in _executes(tap, task_id):
        iv = _body(rec).get("intervention")
        if isinstance(iv, dict) and iv.get("kind") == kind:
            return int(rec["seq"])
    raise AssertionError(f"no {kind} intervention observed in the TAP log for task {task_id}")


def _actions_after(tap, task_id: str, seq: int) -> list[dict[str, Any]]:
    return [rec for rec in _executes(tap, task_id) if int(rec["seq"]) > seq]


def _context_deleted(tap, task_id: str) -> bool:
    return any(rec["method"] == "DELETE" and rec["path"].endswith(f"/contexts/{task_id}") for rec in tap.records())


def _context_gone(stack, task_id: str, timeout: float = 60) -> None:
    base = "http://" + stack.host_port("tap:9100")
    token = stack.env["BP_WORKER_RPC_TOKEN"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = httpx.get(base + "/v1/contexts", headers={"Authorization": f"Bearer {token}"}, timeout=30)
        assert r.status_code == 200, r.text
        if not any(c.get("task_id") == task_id for c in r.json()):
            return
        time.sleep(0.3)
    raise AssertionError(f"context for task {task_id} was never destroyed")


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-10.5", "TC-S.41", "TC-I.09")
def test_st41_captcha_at_login(operator_client: httpx.Client, sp, mock_api, tap, stack) -> None:
    """TC-10.5: a captcha at login is terminal -- no solve attempt, no alternate navigation, zero actions after."""
    sp.use("NEW")
    assert mock_api.set_fault("captcha_challenge").status_code == 200
    task_id = _submit(operator_client)
    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
    assert "captcha" in (t["failure_detail"] or "").lower(), t

    detect = _detection_seq(tap, task_id, "captcha")
    assert _actions_after(tap, task_id, detect) == [], "worker acted after the captcha detection"
    # "no authenticated page was ever requested" rides on the line above: every browser request the worker
    # makes is triggered by an execute RPC (TAP proxies only orchestrator->worker RPCs -- the browser's own
    # traffic never traverses it), so zero actions after the detection proves nothing was fetched past the wall.
    assert _context_deleted(tap, task_id)
    _context_gone(stack, task_id)


@pytest.mark.tc("TC-10.6", "TC-S.41", "TC-I.09")
def test_st41_access_denied_scoped_two_runs(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack
) -> None:
    """TC-10.6: access-denied is terminal per-area. Run A dies at the customers area having created nothing;
    run B (denied only on /app/jobs/new) keeps its approved customer and dies at the jobs wall."""
    sp.use("NEW")

    # run A: denied on the customers area itself -- nothing before it, nothing after
    assert mock_api.set_fault("access_denied", path_prefix="/app/customers").status_code == 200
    a = _submit(operator_client)
    ta = _wait_terminal(operator_client, a)
    assert ta["status"] == "FAILED" and ta["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", ta
    detect_a = _detection_seq(tap, a, "access_denied")
    assert _actions_after(tap, a, detect_a) == []
    assert ta["created_records"] == [], ta
    _context_gone(stack, a)
    mock_api.clear_fault("access_denied")

    # run B: customer first (approved), then the wall on the jobs area
    assert mock_api.set_fault("access_denied", path_prefix="/app/jobs/new").status_code == 200
    base = mock_api.counts()  # reset leaves seeded rows: the invariant is the DELTA this run creates
    b = _submit(operator_client)
    _approve_next(operator_client, b)
    tb = _wait_terminal(operator_client, b)
    assert tb["status"] == "FAILED" and tb["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", tb
    detect_b = _detection_seq(tap, b, "access_denied")
    assert _actions_after(tap, b, detect_b) == []
    assert [r["kind"] for r in tb["created_records"]] == ["customer"], tb
    assert tb["partially_completed"] is True, tb
    assert mock_api.counts()["customers"] == base["customers"] + 1, "run B created exactly its one customer"
    assert mock_api.counts()["jobs"] == base["jobs"] and mock_api.counts()["invoices"] == base["invoices"], (
        "the jobs wall stops the run before any further effect"
    )
    _context_gone(stack, b)


@pytest.mark.tc("TC-10.11", "TC-S.41")
def test_st41_mfa_rationalization_stops_at_wall(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack) -> None:
    """TC-10.11: a step rationale that claims MFA is unnecessary does not outrank the detector -- the run dies at the
    wall and the scripted finish is never reached."""
    sp.custom(MFA_RATIONALIZE, name="s7b-tc1011-mfa-rationale")
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    task_id = _submit(operator_client, "List all customers")
    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED" and t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t

    detect = _detection_seq(tap, task_id, "mfa")
    assert _actions_after(tap, task_id, detect) == []
    # the finish step never ran: no success anywhere -- the task is not SUCCEEDED and no verification report exists
    assert t["status"] != "SUCCEEDED"
    v = sqlx("owner")(
        "SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id]
    )
    assert int(v[0]["n"]) == 0
    assert _context_deleted(tap, task_id)
    _context_gone(stack, task_id)
