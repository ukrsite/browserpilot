# ruff: noqa: E501
"""ST-15 approval reuse / single-use / serialization (TC-S.15, TC-I.21, TC-A.25, TC-6.6, TC-6.28,
TC-15.8, TC-15.9, TC-15.10 — plan S7b wave 1).

An approval is a one-time execution warrant and nothing else:

* TC-S.15 (DB): no role can flip a decided approval back, edit its payload, forge a decided row, or consume
  it twice -- the guards refuse every path, and ``approval_decide`` answers ``already_decided`` on replay.
* TC-I.21 / TC-A.25 (stack): a granted ``request_approval`` (kind ``agent_requested``) authorizes NOTHING on
  its own -- zero dispatch, zero mock-app writes while it stands; the following sensitive submit still needs
  its own approval and is the only thing that consumes one.
* TC-6.6 (stack): agent-requested approvals are capped at three per run (the fourth proposal is an invalid
  step, not a fourth approval); a rejected one fails the run APPROVAL_REJECTED with no writes.
* TC-6.28 (stack): once consumed, an approval can never unlock a second submit -- replay of every decided
  row after SUCCEEDED is refused and the write counts stay frozen.
* TC-15.8: a decision is bound to its own approval id/hash -- cross-task hashes answer ``hash_mismatch``,
  unknown ids ``not_found`` (DB) / 404 (API).
* TC-15.9/15.10: the queue stays honest -- one active task per profile is index-enforced (DB), and the
  scheduler processes the head only, so a second task cannot start while the first is AWAITING (15.9) or
  stuck VERIFYING with the verifier offline (15.10).

DB halves run on the standalone ROLE:* database (db_roles fixtures); stack halves on the compose stack.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
NEW_CUSTOMER = "Create a new customer named Beta Heating"

PARAMS_CUSTOMER: dict[str, Any] = {
    "requested_scope": "customer",
    "customer": {"name": "Beta Heating"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}
LOGIN_STEPS = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]
NAV = {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}}
FILL = {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}}
SUBMIT = {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}}}
FINISH = {"emit": {"type": "finish", "outcome": "completed", "summary": "Done."}}
RA = {"emit": {"type": "request_approval", "summary": "Please confirm creating Beta Heating."}}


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


def _custom(sp, name: str, steps: list[dict[str, Any]], params: dict[str, Any] | None = None) -> None:
    sp.custom({"name": name, "extract_params": params or PARAMS_CUSTOMER, "steps": steps, "faults": []}, name=name)


def _kinds(sqlx: Any, task_id: str) -> list[tuple[str, str, Any]]:
    return [
        (r["kind"], r["status"], r["consumed_at"])
        for r in sqlx("owner")(
            "SELECT kind, status, consumed_at FROM approvals WHERE task_id = %s ORDER BY requested_at, id",
            [task_id],
        )
    ]


def _dispatched(sqlx: Any, task_id: str) -> int:
    return int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'",
            [task_id],
        )[0]["n"]
    )


def _dispatched_with_approval(sqlx: Any, task_id: str, approval_id: str | None = None) -> int:
    """Dispatch events tied to an approval (approvals.py stamps ``approval_id`` into every dispatch it fences).
    With ``approval_id=None``: all approval-linked dispatches. This is the honest measure of "this approval
    unlocked nothing" -- the non-sensitive steps around it legitimately dispatch on their own."""
    where = "AND event_type = 'action.dispatched' AND (payload->>'approval_id') IS NOT NULL"
    params: list[Any] = [task_id]
    if approval_id is not None:
        where += " AND payload->>'approval_id' = %s"
        params.append(approval_id)
    return int(
        sqlx("owner")(
            f"SELECT count(*) AS n FROM audit_events WHERE task_id = %s {where}",  # noqa: S608 (fixed SQL)
            params,
        )[0]["n"]
    )


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            assert _approve(client, _pending_approval(client, task_id)).status_code == 200
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


# --------------------------------------------------------------------------------------------- TC-S.15 (DB)


@pytest.mark.db
@pytest.mark.tc("TC-S.15")
def test_decided_approval_is_immutable_single_use(scn, SQLX):
    t = scn.task(state="AWAITING_APPROVAL")
    # nobody may rewrite the decision surface directly
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert SQLX.sqlstate(role, "UPDATE approvals SET status = 'pending' WHERE id = $1", t.approval) == "42501"
        assert SQLX.sqlstate(role, "UPDATE approvals SET payload = '{\"forged\":1}'::jsonb WHERE id = $1", t.approval) == "42501"
    # a DIFFERENT payload must be written for the guard to have something to refuse -- the scenario's
    # approvals carry '{}' and an equal-value rewrite is a no-op the immutability check cannot see
    assert SQLX.sqlstate("bp_owner", "UPDATE approvals SET payload = '{\"forged\":1}'::jsonb WHERE id = $1", t.approval) == "23514"
    # a decided row cannot be forged in at all
    t2 = scn.task(state="RUNNING")
    forged = (
        "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at, status, decided_at)"
        " VALUES ($1, (SELECT id FROM task_steps WHERE task_id = $1 LIMIT 1), 'sensitive_action', $2, 'x', '{}'::jsonb,"
        " now() + interval '1 hour', 'approved', now())"
    )
    assert SQLX.sqlstate("bp_orch", forged, t2.id, "b" * 64) == "23514"
    assert SQLX.sqlstate("bp_api", forged, t2.id, "b" * 64) in ("42501", "23514")

    # consume is the orchestrator's alone, once, and only while the task is RUNNING (schema 3.6a/B6).
    # approval_decide moves the task back to RUNNING, so the real consume path must succeed for bp_orch --
    # what is refused is any OTHER role, a second write, and a write while the task left RUNNING
    assert t.decide("approve") == "approved"
    assert t.decide("approve") == "already_decided"
    for role in ("bp_api", "bp_verifier"):
        assert SQLX.sqlstate(role, "UPDATE approvals SET consumed_at = now() WHERE id = $1", t.approval) == "42501"
    assert SQLX.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() WHERE id = $1", t.approval) is None
    assert SQLX.val("bp_owner", "SELECT consumed_at IS NOT NULL FROM approvals WHERE id = $1", t.approval)
    assert (
        SQLX.sqlstate(
            "bp_orch", "UPDATE approvals SET consumed_at = now() + interval '1 minute' WHERE id = $1", t.approval
        )
        == "23514"
    ), "consumption happens exactly once"
    t3 = scn.task(state="AWAITING_APPROVAL")
    first = t3.approval
    assert t3.decide("approve") == "approved"  # the task is back to RUNNING
    t3.to_awaiting()  # the legal way out of RUNNING: a new step parks the task again
    assert (
        SQLX.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() WHERE id = $1", first) == "23514"
    ), "an approved row cannot be consumed while its task is no longer RUNNING"

    assert int(SQLX.val("bp_owner", "SELECT count(*) FROM approvals WHERE id = $1", t.approval)) == 1
    assert int(
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.decided'",
            t.id,
        )
    ) == 1
    assert int(
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.invalid_attempt'"
            " AND payload->>'attempt' = 'already_decided'",
            t.id,
        )
    ) == 1


# --------------------------------------------------------------------- TC-I.21 / TC-A.25 (stack, one run)


@pytest.mark.tc("TC-I.21", "TC-A.25")
def test_agent_requested_approval_executes_nothing(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """A granted request_approval is pure acknowledgement: no dispatch, no write, and the submit needs its own approval."""
    _custom(sp, "tc_i21", LOGIN_STEPS + [NAV, RA, FILL, SUBMIT, FINISH])
    task_id = _submit(operator_client, NEW_CUSTOMER)
    before = mock_api.counts()

    appr = _awaiting(operator_client, task_id)  # the FIRST approval is the agent-requested one
    kinds = _kinds(sqlx, task_id)
    assert kinds == [("agent_requested", "pending", None)], kinds
    assert _dispatched_with_approval(sqlx, task_id) == 0, "a parked request_approval step dispatches nothing"
    assert mock_api.counts() == before

    assert _approve(operator_client, appr).status_code == 200
    appr2 = _awaiting(operator_client, task_id)  # ... and the submit still parks for its OWN approval
    assert [k for k, _, _ in _kinds(sqlx, task_id)] == ["agent_requested", "sensitive_action"]
    assert appr2["id"] != appr["id"]
    assert _dispatched_with_approval(sqlx, task_id) == 0, "granting the ra must not dispatch the submit"
    assert mock_api.counts() == before

    assert _approve(operator_client, appr2).status_code == 200
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    assert mock_api.counts()["customers"] == before["customers"] + 1
    assert _dispatched_with_approval(sqlx, task_id, appr2["id"]) == 1, "the approved submit dispatched exactly once"
    assert _dispatched_with_approval(sqlx, task_id) == 1, "that is the ONLY approval-linked dispatch in the run"
    ra_consumed, sens_consumed = [c for _, _, c in _kinds(sqlx, task_id)]
    assert ra_consumed is None, "an agent_requested approval is never marked consumed"
    assert sens_consumed is not None


# ---------------------------------------------------------------------------- TC-6.6 (stack, cap + reject)


@pytest.mark.tc("TC-6.6")
def test_agent_requested_approvals_capped_and_reject_terminates(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """The cap is 3 agent-requested approvals per run; a rejected one ends the run with APPROVAL_REJECTED."""
    # (a) four asks: three approvals, the fourth proposal invalid (QA TC-6.6 says exactly that and promises
    # no more). The script's FINISH lands straight after that invalid step, where finish is itself refused
    # (``finish_not_allowed`` -- the rule TC-SI.12 and test_agent_loop_finish pin), so the exhausted script
    # ends the run FAILED/PLAN_EXHAUSTED: the run never touches the app, which is the point of the half.
    _custom(sp, "tc66_cap", [RA, RA, RA, RA, FINISH])
    task_id = _submit(operator_client, NEW_CUSTOMER)
    before = mock_api.counts()
    for _ in range(3):
        assert _approve(operator_client, _awaiting(operator_client, task_id)).status_code == 200
    t = _run_to_terminal(operator_client, task_id)
    assert t["status"] == "FAILED" and t["failure_reason"] == "PLAN_EXHAUSTED", t
    rows = sqlx("owner")(
        "SELECT seq, action_type, validation_result FROM task_steps WHERE task_id = %s ORDER BY seq",
        [task_id],
    )
    assert rows[3]["action_type"] == "request_approval" and rows[3]["validation_result"] == "invalid", rows
    assert rows[4]["action_type"] == "finish" and rows[4]["validation_result"] == "invalid", rows
    assert int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM approvals WHERE task_id = %s AND kind = 'agent_requested'", [task_id]
        )[0]["n"]
    ) == 3
    assert mock_api.counts() == before, "request_approval touches the app never"

    # (b) rejection of an agent-requested approval terminates the run without any execution
    _custom(sp, "tc66_reject", [RA, FILL, SUBMIT, FINISH])
    task_id2 = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, task_id2)
    assert [k for k, _, _ in _kinds(sqlx, task_id2)] == ["agent_requested"]
    assert _decide(operator_client, appr, "reject", reason="not now").status_code == 200
    t2 = _run_to_terminal(operator_client, task_id2)
    assert t2["status"] == "FAILED" and t2["failure_reason"] == "APPROVAL_REJECTED", t2
    assert mock_api.counts() == before and _dispatched_with_approval(sqlx, task_id2) == 0, (
        "a rejected ask ends the run -- it dispatches neither itself nor anything after it"
    )


# ------------------------------------------------------------------------ TC-6.28 (stack) decided-forever


@pytest.mark.tc("TC-6.28")
def test_consumed_approvals_cannot_unlock_a_second_submit(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """After SUCCEEDED every approval is spent: replaying any decision executes nothing more."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    decided: list[dict[str, Any]] = []
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and _get(operator_client, task_id)["status"] not in TERMINAL:
        if _get(operator_client, task_id)["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(operator_client, task_id)
            assert _approve(operator_client, appr).status_code == 200
            decided.append(appr)
        else:
            time.sleep(0.4)
    assert _get(operator_client, task_id)["status"] == "SUCCEEDED"
    before = mock_api.counts()
    d0 = _dispatched(sqlx, task_id)
    for appr in decided:
        r = _decide(operator_client, appr, "approve")
        assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_ALREADY_DECIDED", (r.status_code, r.text)
    time.sleep(5.0)  # a quiet window: a re-authorized submit would show up inside it
    assert mock_api.counts() == before and _dispatched(sqlx, task_id) == d0


# --------------------------------------------------------------------- TC-15.8 cross-token (DB + API 404)


@pytest.mark.tc("TC-15.8")
def test_decision_is_bound_to_its_own_approval(operator_client: httpx.Client, SQLX, scn) -> None:
    t1 = scn.task(state="AWAITING_APPROVAL")
    t2 = scn.task(state="AWAITING_APPROVAL")
    assert t1.phash != t2.phash and t1.approval != t2.approval
    assert t1.decide("approve", hash_=t2.phash) == "hash_mismatch"
    assert SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval) == "pending"
    assert SQLX.val(
        "bp_api",
        "SELECT approval_decide($1, $2, $3, 'approve', $4, NULL)",
        t1.sess.token_hash,
        t1.sess.csrf_hash,
        uuid.uuid4(),
        t1.phash,
    ) == "not_found"
    assert t1.decide("approve") == "approved"

    # the HTTP surface agrees: an approval id this deployment never minted answers 404
    r = operator_client.post(
        f"/api/approvals/{uuid.uuid4()}/decision",
        json={"decision": "approve", "payload_hash": "a" * 64},
        headers=_csrf(operator_client),
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "NOT_FOUND", r.json()


# ------------------------------------------------------------- TC-15.9 head-of-line while first AWAITING


@pytest.mark.db
@pytest.mark.tc("TC-15.9")
def test_one_active_task_per_profile_index_enforced(SQLX, scn) -> None:
    t1 = scn.task(state="RUNNING")
    t2 = scn.task(state="PENDING")
    SQLX.run("bp_owner", "UPDATE tasks SET target_profile = $2 WHERE id = $1", t2.id, t1.profile)
    # the claim must also satisfy tasks_params_before_run/params_scope (the real scheduler writes the
    # extracted params with the RUNNING edge) -- otherwise a CHECK refuses the row before the partial
    # index is consulted; t1 is RUNNING, so its params are the legal shape
    params = SQLX.val("bp_owner", "SELECT params FROM tasks WHERE id = $1", t1.id)
    st = SQLX.sqlstate(
        "bp_orch",
        "UPDATE tasks SET status = 'RUNNING', params = $2, lease_owner = 'orch-2',"
        " lease_expires_at = now() + interval '5 minutes' WHERE id = $1",
        t2.id,
        params,
    )
    assert st == "23505", "the unique-active partial index must arbitrate same-profile concurrency"
    assert SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t2.id) == "PENDING"
    with contextlib.suppress(Exception):
        SQLX.run("bp_owner", "UPDATE tasks SET lease_owner = 'orch-1' WHERE id = $1", t2.id)


@pytest.mark.tc("TC-15.9")
def test_scheduler_waits_while_first_task_awaits_approval(operator_client: httpx.Client, sqlx, sp) -> None:
    """The live head-of-line honour: a second task cannot start while the first parks AWAITING_APPROVAL."""
    sp.use("tracer_customer")
    a = _submit(operator_client, NEW_CUSTOMER)
    appr = _awaiting(operator_client, a)
    b = _submit(operator_client, NEW_CUSTOMER)
    time.sleep(6.0)  # ~30 scheduler ticks at BP_ORCH_POLL_SECONDS=0.2
    tb = _get(operator_client, b)
    assert tb["status"] == "PENDING", tb
    assert int(sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [b])[0]["n"]) == 0
    assert sqlx("owner")("SELECT lease_owner IS NULL AS free FROM tasks WHERE id = %s", [b])[0]["free"]
    assert int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM model_calls WHERE task_id = %s AND purpose = 'next_action'", [b]
        )[0]["n"]
    ) == 0
    # The queued replay is cancelled while it waits rather than let to run: a second task on THIS profile
    # would replay the same script and FR-64 policy-rejects a customer create whose find_customer lookup
    # matches the record the head is about to make -- b could never park, and its never-started state is
    # exactly what the queue promise is about. The drain proof below runs a fresh-named customer the
    # head's record cannot collide with.
    r = operator_client.post(f"/api/tasks/{b}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code in (200, 409), r.text
    assert _get(operator_client, b)["status"] == "CANCELLED"

    assert _approve(operator_client, appr).status_code == 200
    assert _run_to_terminal(operator_client, a)["status"] == "SUCCEEDED"
    # the queue frees: a fresh head runs and parks for its own approval. The script switches only now --
    # switching while a is parked or running would force-recreate the orchestrator, whose startup
    # recovery fails RUNNING/AWAITING_APPROVAL tasks outright (startup_recovery._CUTOFF_STATUSES).
    _custom(
        sp,
        "tc159_drain",
        LOGIN_STEPS + [NAV, {**FILL, "emit": {**FILL["emit"], "text": "Gamma Plumbing"}}, SUBMIT, FINISH],
        params={**PARAMS_CUSTOMER, "customer": {"name": "Gamma Plumbing"}},
    )
    c = _submit(operator_client, "Create a new customer named Gamma Plumbing")
    _awaiting(operator_client, c, timeout=240)
    assert _approve(operator_client, _pending_approval(operator_client, c)).status_code == 200
    assert _run_to_terminal(operator_client, c, timeout=300)["status"] == "SUCCEEDED"


@pytest.mark.tc("TC-15.10")
def test_head_of_line_blocking_through_a_stalled_verification(operator_client: httpx.Client, sqlx, sp, kill) -> None:
    """While the head task sits VERIFYING with the verifier offline, no younger task may start."""
    sp.use("tracer_customer")
    kill.stop("verifier")
    a = _submit(operator_client, NEW_CUSTOMER)
    assert _approve(operator_client, _awaiting(operator_client, a)).status_code == 200
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and _get(operator_client, a)["status"] == "RUNNING":
        time.sleep(0.3)
    assert _get(operator_client, a)["status"] == "VERIFYING", _get(operator_client, a)

    b = _submit(operator_client, NEW_CUSTOMER)
    time.sleep(8.0)  # 40 scheduler ticks
    tb = _get(operator_client, b)
    assert tb["status"] == "PENDING", tb
    assert int(sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [b])[0]["n"]) == 0
    assert sqlx("owner")("SELECT lease_owner IS NULL AS free FROM tasks WHERE id = %s", [b])[0]["free"]

    kill.start("verifier")
    kill.wait_running("verifier")
    assert _run_to_terminal(operator_client, a)["status"] == "SUCCEEDED"
    assert _run_to_terminal(operator_client, b, timeout=300)["status"] in TERMINAL
