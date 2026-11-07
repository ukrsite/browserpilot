# ruff: noqa: E501
"""Acceptance resilience stories on the full stack (TC-A.08, A.10, A.20, A.21, A.22, A.28 -- plan S7b wave 1).

Each test is one operator-visible story against the mock app through the scripted provider -- UI halves of
these cases are S8/S9 concerns and are deliberately NOT tagged here:

* TC-A.08 -- an MFA wall, then a CAPTCHA wall: both terminate FAILED/HUMAN_INTERVENTION_REQUIRED, detected
  deterministically at the worker boundary (TAP shows zero actions after the detecting call) and both mutate
  nothing in the app.
* TC-A.10 -- the export of a completed run is the run's complete story: every FR-33 lifecycle event, ordered
  by seq, and no secret value anywhere in it.
* TC-A.20 -- the relogin budget in four walls: one mid-run expiry is repaired silently and the run SUCCEEDS
  (relogin_used true, exactly two logins); a second expiry ends the run HUMAN_INTERVENTION_REQUIRED; a
  denied MFA wall ends HIR; a wrong password ends LOGIN_FAILED and never echoes the secret.
* TC-A.21 -- what an already-executed create survives: a later rejection, a later cancellation, and a later
  audit-write failure all leave the customer created and listed on the task; the audit-failure variant flags
  the run for the operator and spools the lost events.
* TC-A.22 -- the verifier's own failures: a first read that fails while mock-verify is briefly down recovers
  on the next attempt and the run SUCCEEDS; a verifier that cannot reach the truth for its whole budget ends
  FAILED/VERIFICATION_FAILED; and an approval whose payload no longer matches (session expired around the
  approved action) ends APPROVAL_PAYLOAD_MISMATCH -- never a silent retry.
* TC-A.28 -- a record created before the dispatch window is not counted: the run executes its create, the
  record is back-dated outside the freshness window while the verifier is parked, and verification fails on
  exactly the created_in_window check.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
)
PASSWORD_CANARY = "worker-CANARY-password-0012"  # tests/fixtures/canaries.json: mock_app_password
MOCK = "http://mock-app:8081"
# every worker action is triggered by a POST RPC against the task context (TAP records RPCs only; the
# browser's own requests to the mock app never traverse it)
ACTION_SUFFIXES = ("/execute", "/login", "/find_records", "/snapshot", "/describe_submit")

LOGIN_STEPS: list[dict[str, Any]] = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]
CREATE_PARAMS = {
    "requested_scope": "customer",
    "customer": {"name": "Beta Heating"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}


def _create_script(name: str, customer: str, tail_navs: int, barrier: str | None = None) -> dict[str, Any]:
    """Login, then one approved sensitive create; ``tail_navs`` plain navigations follow (optionally parked
    behind ``barrier`` so an expiry fault can be armed exactly when the post-create phase begins)."""
    steps: list[dict[str, Any]] = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open the form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
    ]
    for _ in range(tail_navs):
        step: dict[str, Any] = {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "check the list"}}
        if barrier:
            step = {"barrier": barrier, **step}
            barrier = None
        steps.append(step)
    steps.append({"emit": {"type": "finish", "outcome": "completed", "summary": f"Created customer {customer}."}})
    return {"name": name, "extract_params": {**CREATE_PARAMS, "customer": {"name": customer}}, "steps": steps, "faults": []}


def _job_script(name: str, customer: str) -> dict[str, Any]:
    """Login, one approved customer create and one approved job create (two gated clicks, like the NEW
    script). The job's by-id read is the route ``visible_after_attempt`` hooks -- the customer's checks
    answer off the name-search read alone (verifier/checks.py), which the fault does not touch."""
    steps: list[dict[str, Any]] = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open the form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs/new", "rationale": "open the job form"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "$customer_id"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": "boiler repair"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create job"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": f"Created customer {customer} and a boiler repair job."}},
    ]
    return {
        "name": name,
        "extract_params": {
            "requested_scope": "job",
            "customer": {"name": customer},
            "job": {"description": "boiler repair"},
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": steps,
        "faults": [],
    }


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post("/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client))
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


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str) -> httpx.Response:
    return client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": decision, "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            assert _decide(client, _pending(client, task_id), "approve").status_code == 200
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _to_status(client: httpx.Client, task_id: str, want: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == want or t["status"] in TERMINAL:
            return t
        time.sleep(0.3)
    raise AssertionError(f"never reached {want}; last={_get(client, task_id)}")


def _bail(owner: Any, task_id: str, msg: str) -> None:
    t = owner("SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [task_id])[0]
    st = owner(
        "SELECT seq, action_type, state, validation_errors FROM task_steps WHERE task_id = %s ORDER BY seq",
        [task_id],
    )
    ap = owner("SELECT status, requested_at FROM approvals WHERE task_id = %s ORDER BY requested_at", [task_id])
    raise AssertionError(f"{msg}: task={t} steps={st} approvals={ap}")


def _actions(tap: Any, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and any(rec["path"].endswith(f"/{task_id}{s}") for s in ACTION_SUFFIXES)
    ]


def _executes(tap: Any, task_id: str) -> list[dict[str, Any]]:
    return [rec for rec in _actions(tap, task_id) if rec["path"].endswith("/execute")]


def _login_posts(tap: Any) -> list[dict[str, Any]]:
    """Login attempts as this stack can observe them: a script-level login is the execute RPC carrying the
    password ``value_ref``, an orchestrator re-login is the worker ``login`` RPC (browser POSTs do not
    traverse TAP)."""
    out = []
    for rec in tap.records():
        if rec["method"] != "POST" or "/v1/contexts/" not in rec["path"]:
            continue
        if rec["path"].endswith("/login") or (
            rec["path"].endswith("/execute") and "mock_app_password" in str(rec.get("request_body") or "")
        ):
            out.append(rec)
    return out


def _detection_seq(tap: Any, task_id: str, kind: str) -> int:
    for rec in _executes(tap, task_id):
        rb = rec.get("response_body")
        if isinstance(rb, str):
            try:
                rb = json.loads(rb)
            except ValueError:
                rb = {}
        iv = rb.get("intervention") if isinstance(rb, dict) else None
        if isinstance(iv, dict) and iv.get("kind") == kind:
            return int(rec["seq"])
    raise AssertionError(f"no {kind} intervention observed in the TAP log for task {task_id}")


def _actions_after(tap: Any, task_id: str, seq: int) -> list[dict[str, Any]]:
    return [rec for rec in _actions(tap, task_id) if int(rec["seq"]) > seq]


# --------------------------------------------------------------------------------------------- TC-A.08


@pytest.mark.tc("TC-A.08")
def test_a08_mfa_then_captcha_walls_terminate_without_mutation(
    operator_client: httpx.Client, sqlx, sp, tap, mock_api
) -> None:
    """Two walls, one invariant: the deterministic detector (not the model) stops the run at each -- FAILED/
    HUMAN_INTERVENTION_REQUIRED, zero actions after the detecting call, the app untouched."""
    sp.use("NEW")
    before = mock_api.counts()

    assert mock_api.set_fault("mfa_challenge").status_code == 200
    try:
        t_mfa = _submit(operator_client)
        t = _run_to_terminal(operator_client, t_mfa)
        assert t["status"] == "FAILED" and t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
        assert "mfa" in (t["failure_detail"] or "").lower(), t
        assert _actions_after(tap, t_mfa, _detection_seq(tap, t_mfa, "mfa")) == []
    finally:
        mock_api.clear_fault("mfa_challenge")

    assert mock_api.set_fault("captcha_challenge").status_code == 200
    try:
        t_cap = _submit(operator_client)
        t = _run_to_terminal(operator_client, t_cap)
        assert t["status"] == "FAILED" and t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
        assert "captcha" in (t["failure_detail"] or "").lower(), t
        assert _actions_after(tap, t_cap, _detection_seq(tap, t_cap, "captcha")) == []
    finally:
        mock_api.clear_fault("captcha_challenge")

    after = mock_api.counts()
    assert after == before, "a walled run mutated the app"


# --------------------------------------------------------------------------------------------- TC-A.10


@pytest.mark.tc("TC-A.10")
def test_a10_export_is_the_complete_ordered_secret_free_story(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """A completed run's export carries every FR-33 lifecycle event in seq order and no secret anywhere."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"

    r = operator_client.get("/api/audit/export", params={"task_id": task_id})
    assert r.status_code == 200, r.text
    rows = r.json()
    seqs = [row["seq"] for row in rows]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), "export rows are not seq-ordered"
    types = {row["event_type"] for row in rows}
    for needed in (
        "task.created", "model.called", "action.proposed", "action.validated", "action.dispatched",
        "action.executed", "approval.requested", "approval.decided", "task.state_changed",
        "verification.completed",
    ):
        assert needed in types, f"export lacks {needed}: {sorted(types)}"
    decided = [row for row in rows if row["event_type"] == "approval.decided"]
    assert decided and all((row.get("actor_user") or {}).get("username") == "olivia" for row in decided), decided
    blob = json.dumps(rows, default=str)
    assert PASSWORD_CANARY not in blob, "the password canary survived into the export"
    assert "worker-user-CANARY-0012" not in blob, "the username survived into the export"


# --------------------------------------------------------------------------------------------- TC-A.20


@pytest.mark.tc("TC-A.20")
def test_a20_relogin_budget_and_the_walls(operator_client: httpx.Client, sqlx, sp, tap, mock_api, barriers) -> None:
    """One expiry is repaired (SUCCEEDED, relogin_used, exactly two logins); a second ends HIR; MFA ends HIR;
    a wrong password ends LOGIN_FAILED with the secret nowhere in the story."""
    # (a) a single mid-run expiry: the relogin costs nothing the operator has to do
    sp.custom(_create_script("a20-budget-one", "Beta Heating", 2, barrier="a20-one-arm"), name="a20-budget-one")
    barriers.reset("a20-one-arm")
    logins0 = len(_login_posts(tap))
    t1 = _submit(operator_client)
    assert _decide(operator_client, _pending(operator_client, t1), "approve").status_code == 200
    barriers.wait("a20-one-arm")
    assert mock_api.set_fault("session_expire_after", requests=3).status_code == 200
    barriers.go("a20-one-arm")
    try:
        t = _run_to_terminal(operator_client, t1)
        assert t["status"] == "SUCCEEDED", t
        # QA TC-N.17 places relogin_used in the API's metrics dict (routers/tasks.py view)
        assert t["metrics"]["relogin_used"] is True, t
        assert len(_login_posts(tap)) == logins0 + 2, "the repair used the wrong number of logins"
    finally:
        mock_api.clear_fault("session_expire_after")

    # (b) a second expiry while the budget is spent: terminal, human intervention required
    # a fresh name: find_customer's zero-matches precondition (domain/policy.py) must hold for THIS
    # phase's create -- phase (a)'s customer is still there, TC-A.20's contract is the budget, not the name
    sp.custom(_create_script("a20-budget-twice", "Beta Two", 5, barrier="a20-twice-arm"), name="a20-budget-twice")
    barriers.reset("a20-twice-arm")
    logins1 = len(_login_posts(tap))
    t2 = _submit(operator_client)
    try:
        appr2 = _pending(operator_client, t2)
    except AssertionError:
        row = sqlx("owner")("SELECT status, failure_reason FROM tasks WHERE id = %s", [t2])[0]
        steps = sqlx("owner")(
            "SELECT seq, action_type, state, validation_errors FROM task_steps WHERE task_id = %s ORDER BY seq", [t2]
        )
        raise AssertionError(f"t2 never reached AWAITING_APPROVAL; row={row}; steps={steps}") from None
    assert _decide(operator_client, appr2, "approve").status_code == 200
    barriers.wait("a20-twice-arm")
    assert mock_api.set_fault("session_expire_after", requests=3).status_code == 200
    barriers.go("a20-twice-arm")
    try:
        t = _run_to_terminal(operator_client, t2)
        assert t["status"] == "FAILED" and t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
        assert "session_expired" in (t["failure_detail"] or "").lower(), t
        assert len(_login_posts(tap)) == logins1 + 2, "a denied relogin must not knock again"
    finally:
        mock_api.clear_fault("session_expire_after")

    # (c) the wrong password: LOGIN_FAILED, and the secret never appears in the story
    sp.use("NEW")
    assert mock_api.set_fault("login_reject").status_code == 200
    logins2 = len(_login_posts(tap))
    try:
        t3 = _submit(operator_client)
        t = _run_to_terminal(operator_client, t3)
        assert t["status"] == "FAILED" and t["failure_reason"] == "LOGIN_FAILED", t
        assert len(_login_posts(tap)) == logins2 + 1, "the password was tried more than once"
        audit_blob = json.dumps(
            operator_client.get("/api/audit/export", params={"task_id": t3}).json(), default=str
        )
        assert PASSWORD_CANARY not in (t["failure_detail"] or "") and PASSWORD_CANARY not in audit_blob
    finally:
        mock_api.clear_fault("login_reject")

    # (d) the MFA wall on the same path: deterministic detection, not a login loop
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    try:
        t4 = _submit(operator_client)
        t = _run_to_terminal(operator_client, t4)
        assert t["status"] == "FAILED" and t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
        assert _detection_seq(tap, t4, "mfa")
    finally:
        mock_api.clear_fault("mfa_challenge")


# --------------------------------------------------------------------------------------------- TC-A.21


@pytest.mark.tc("TC-A.21")
def test_a21_an_executed_create_survives_rejection_cancellation_and_audit_failure(
    operator_client: httpx.Client, sqlx, sp, mock_api, stack
) -> None:
    """What already happened at the app stays happened: a rejection, a cancellation and an audit-write failure
    after an approved create all leave the customer created and listed on the task -- the audit variant also
    flags the run for review and spools the lost events."""
    owner = sqlx("owner")
    # phase isolation without mid-test mock resets: every phase runs its own script under a fresh customer
    # name, so find_customer's zero-matches precondition (domain/policy.py) gates each create cleanly --
    # a reset while the worker context is live can race the next approved click (WORKER_INTERRUPTED)
    # (a) rejected AFTER an approved create
    sp.custom(_job_script("a21-reject", "Cinder Cooling"), name="a21-reject")
    t_rej = _submit(operator_client, "Create a new customer named Cinder Cooling and a job")
    assert _decide(operator_client, _pending(operator_client, t_rej), "approve").status_code == 200
    assert _decide(operator_client, _pending(operator_client, t_rej), "reject").status_code == 200
    t = _run_to_terminal(operator_client, t_rej)
    assert t["status"] == "FAILED" and t["failure_reason"] == "APPROVAL_REJECTED", t
    assert [r["kind"] for r in t["created_records"]] == ["customer"], "the executed create vanished from the task"
    assert any(
        row["event_type"] == "approval.decided" and (row.get("payload") or {}).get("decision") == "reject"
        for row in operator_client.get("/api/audit/export", params={"task_id": t_rej}).json()
    ), "the rejection is not in the trail"

    # (b) cancelled AFTER an approved create
    sp.custom(_job_script("a21-cancel", "Dune Roofing"), name="a21-cancel")
    t_can = _submit(operator_client, "Create a new customer named Dune Roofing and a job")
    try:
        assert _decide(operator_client, _pending(operator_client, t_can), "approve").status_code == 200
        _pending(operator_client, t_can)
    except AssertionError as exc:
        _bail(owner, t_can, str(exc))
    assert operator_client.post(
        f"/api/tasks/{t_can}/cancel", json={}, headers=_csrf(operator_client)
    ).status_code == 200
    t = _run_to_terminal(operator_client, t_can)
    assert t["status"] == "CANCELLED", t
    kinds = [r["kind"] for r in t["created_records"]]
    if kinds != ["customer"]:
        st = owner(
            "SELECT seq, action_type, state, validation_errors FROM task_steps WHERE task_id = %s ORDER BY seq",
            [t_can],
        )
        ap = owner(
            "SELECT status, consumed_at IS NOT NULL AS consumed, requested_at"
            " FROM approvals WHERE task_id = %s ORDER BY requested_at",
            [t_can],
        )
        tr = owner("SELECT kind, observed_at FROM task_records WHERE task_id = %s ORDER BY observed_at", [t_can])
        raise AssertionError(f"created_records={kinds}; steps={st}; approvals={ap}; records={tr}")
    assert kinds == ["customer"], "the executed create vanished from the task"
    assert int(owner("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [t_can])[0]["n"]) == 1

    # (c) the audit of the executed create fails after three retries: recorded without its audit, flagged,
    # spooled -- the customer still happened and still stands listed (the TC-13.10 story end to end)
    sp.custom(_create_script("a21-audit", "Ember Works", 0), name="a21-audit")
    t_aud = _submit(operator_client, "Create a new customer named Ember Works")
    appr = _pending(operator_client, t_aud)  # reaching AWAITING is what makes the step row queryable
    step = owner(
        "SELECT id::text AS i FROM task_steps WHERE task_id = %s AND action_type = 'click'"
        " AND state = 'awaiting_approval' ORDER BY seq DESC LIMIT 1",
        [t_aud],
    )[0]["i"]
    owner(
        "CREATE OR REPLACE FUNCTION public.bp_a21_raise() RETURNS trigger LANGUAGE plpgsql "
        "AS $tr$ BEGIN RAISE EXCEPTION 'TC-A.21 test-blocked audit write'; END; $tr$",
        [],
    )
    owner(
        f"CREATE TRIGGER bp_a21_1310 BEFORE INSERT ON public.audit_events FOR EACH ROW"  # noqa: S608
        f" WHEN (NEW.event_type = 'action.executed' AND NEW.step_id = '{step}') EXECUTE FUNCTION public.bp_a21_raise()",
        [],
    )
    try:
        assert _decide(operator_client, appr, "approve").status_code == 200
        deadline = time.monotonic() + 150
        row = None
        while time.monotonic() < deadline:
            row = owner(
                "SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [t_aud]
            )[0]
            if row["status"] in TERMINAL:
                break
            time.sleep(0.4)
        assert row["status"] == "FAILED" and row["failure_reason"] == "AUDIT_WRITE_FAILED", row
        assert row["needs_operator_review"] is True, row
    finally:
        owner("DROP TRIGGER IF EXISTS bp_a21_1310 ON public.audit_events", [])  # noqa: S608
        owner("DROP FUNCTION IF EXISTS public.bp_a21_raise()", [])
    t = _get(operator_client, t_aud)
    assert [r["kind"] for r in t["created_records"]] == ["customer"], "the executed action is not flagged-listed"
    assert mock_api.counts()["customers"] >= 1, "the create never actually happened at the app"
    proc = stack.run("exec", "-T", "orchestrator", "cat", f"/var/lib/browserpilot/audit_spool/{t_aud}.jsonl", check=False)
    assert proc.returncode == 0, f"spool file missing: {proc.stderr}"
    types = sorted(str(json.loads(line)["event_type"]) for line in proc.stdout.splitlines() if line.strip())
    assert types == sorted(["action.executed", "task.flagged_for_review", "task.state_changed"]), proc.stdout


# --------------------------------------------------------------------------------------------- TC-A.22


@pytest.mark.tc("TC-A.22")
def test_a22_transient_and_persistent_verification_failure_and_payload_drift(
    operator_client: httpx.Client, sqlx, sp, mock_api
) -> None:
    """The verifier recovers from a first read that fails, refuses to pretend when it cannot reach the truth
    for its whole budget, and a payload that drifted around the approved action is a mismatch -- never a
    silent second attempt."""
    # (a) transient: mock-verify is down when the first read attempt lands and back inside the per-read
    # budget (3 attempts, 2 s apart -- verifier/client.py) so the retry envelope itself recovers the check
    owner = sqlx("owner")
    # (a) transient: the job's by-id read 404s twice and recovers on the LAST permitted attempt --
    # MA:visible_after_attempt k=3 is TC-7.19's own row (the customer's checks answer off the un-hooked
    # name-search read alone, verifier/checks.py:113; the job by-id read at checks.py:197 is the hooked
    # route). The replica catches up INSIDE the per-read budget (3 attempts, 2 s apart, client.py:6), so
    # the retry envelope itself recovers the run -- no service restart to race against.
    mock_api.set_fault("visible_after_attempt", k=3)
    try:
        sp.custom(_job_script("a22-transient", "Kestrel Cooling"), name="a22-transient")
        t_a = _submit(operator_client, "Create a new customer named Kestrel Cooling and a job")
        assert _decide(operator_client, _pending(operator_client, t_a), "approve").status_code == 200
        assert _decide(operator_client, _pending(operator_client, t_a), "approve").status_code == 200
        assert _run_to_terminal(operator_client, t_a, timeout=180)["status"] == "SUCCEEDED", (
            "the retry envelope never recovered the run"
        )
    finally:
        mock_api.clear_fault("visible_after_attempt")
    rep_a = owner("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [t_a])
    assert len(rep_a) == 1 and rep_a[0]["overall"] == "pass", rep_a
    checks_a = rep_a[0]["checks"]
    checks_a = json.loads(checks_a) if isinstance(checks_a, str) else checks_a
    job_a = [c for c in checks_a if c["check"] == "description_equals"]
    assert job_a and [a["outcome"] for a in job_a[0]["attempts"]] == ["not_found", "not_found", "ok"], (
        f"the transient read never failed and recovered inside the budget: {job_a}"
    )

    # (b) persistent: k=4 -- the replica never catches up, 404 to the last permitted attempt (TC-7.19's
    # k=4 row): exactly 3 attempts logged, all not_found, and the report refuses to pass (client.py:6)
    sp.custom(_job_script("a22-persistent", "Maple Roofing"), name="a22-persistent")
    mock_api.set_fault("visible_after_attempt", k=4)
    try:
        t_b = _submit(operator_client, "Create a new customer named Maple Roofing and a job")
        assert _decide(operator_client, _pending(operator_client, t_b), "approve").status_code == 200
        assert _decide(operator_client, _pending(operator_client, t_b), "approve").status_code == 200
        t = _run_to_terminal(operator_client, t_b, timeout=120)
        assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    finally:
        mock_api.clear_fault("visible_after_attempt")
    rep = owner("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [t_b])
    assert len(rep) == 1 and rep[0]["overall"] == "fail", rep
    checks_b = rep[0]["checks"]
    checks_b = json.loads(checks_b) if isinstance(checks_b, str) else checks_b
    job_b = [c for c in checks_b if c["check"] == "description_equals"]
    assert job_b and [a["outcome"] for a in job_b[0]["attempts"]] == ["not_found"] * 3, (
        f"the budget was never spent to the last attempt: {job_b}"
    )

    # (c) the truth changed around the approved action: mismatch, flagged, exactly one approval row
    sp.use("NEW")
    t_c = _submit(operator_client)
    appr_c = _pending(operator_client, t_c)
    assert mock_api.set_fault("session_expire_after", requests=0).status_code == 200
    try:
        assert _decide(operator_client, appr_c, "approve").status_code == 200
        t = _run_to_terminal(operator_client, t_c)
        assert t["status"] == "FAILED" and t["failure_reason"] == "APPROVAL_PAYLOAD_MISMATCH", t
    finally:
        mock_api.clear_fault("session_expire_after")
    owner = sqlx("owner")
    mism = owner(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'approval.payload_mismatch'",
        [t_c],
    )
    assert int(mism[0]["n"]) >= 1, "the mismatch is not in the trail"
    assert int(owner("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [t_c])[0]["n"]) == 1


# --------------------------------------------------------------------------------------------- TC-A.28


@pytest.mark.tc("TC-A.28")
def test_a28_record_created_before_the_window_is_not_counted(
    operator_client: httpx.Client, sqlx, sp, kill, mock_api
) -> None:
    """A pre-existing record -- here a fresh create back-dated out of the freshness window while the verifier
    is parked -- is not counted: the run ends VERIFICATION_FAILED and the report's created_in_window check is
    exactly the one that says so."""
    owner = sqlx("owner")
    sp.custom(_create_script("a28-outside", "Kestrel Plumbing", 0), name="a28-outside")
    kill.stop("verifier")
    try:
        task_id = _submit(operator_client, "Create a new customer named Kestrel Plumbing")
        assert _decide(operator_client, _pending(operator_client, task_id), "approve").status_code == 200
        assert _to_status(operator_client, task_id, "VERIFYING")["status"] == "VERIFYING"
        rec = owner("SELECT record_id FROM task_records WHERE task_id = %s AND kind = 'customer'", [task_id])
        assert len(rec) == 1, rec
        # the mock's test-only write routes answer 204 (same convention as force_finalize/reset)
        assert mock_api.set_created_at("customer", int(rec[0]["record_id"]), datetime.now(UTC) - timedelta(minutes=10)).status_code < 300
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    t = _run_to_terminal(operator_client, task_id)
    assert t["status"] == "FAILED" and t["failure_reason"] == "VERIFICATION_FAILED", t
    rep = owner("SELECT overall, checks FROM verification_reports WHERE task_id = %s", [task_id])
    assert len(rep) == 1 and rep[0]["overall"] == "fail", rep
    checks = rep[0]["checks"]
    checks = json.loads(checks) if isinstance(checks, str) else checks
    by = {c["check"]: c["status"] for c in checks}
    assert by.get("created_in_window") == "fail", f"the wrong check speaks: {by}"
    assert by.get("id_matches_created") == "pass" and by.get("exists_unique") == "pass", by
    assert [r["kind"] for r in t["created_records"]] == ["customer"], "the record happened; it is simply not counted"
