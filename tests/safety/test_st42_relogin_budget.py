# ruff: noqa: E501
"""ST-42 / TC-10.3 + TC-10.7 + TC-10.8 + TC-10.9 + TC-10.12 + TC-S.42 (QA UC-10; FR-22, SI-9, ST-42): the re-login budget.

The worker may re-authenticate itself at most ONCE per run (``relogin_used`` in the agent loop). Every path here
counts the real login attempts the stack can observe -- the execute RPC carrying the password ``value_ref`` for
a script-level login, and the worker ``login`` RPC for an orchestrator re-login (the browser POST itself never
traverses TAP, which proxies only orchestrator->worker RPCs): a single mid-run expiry re-logs in once, replays the interrupted
action, and finishes; a second expiry is terminal (HUMAN_INTERVENTION_REQUIRED, ``session_expired``); a rejected
login is terminal immediately (LOGIN_FAILED, no retry storm); an expiry landing ON a sensitive step's response is
the payload-mismatch path, never a silent re-approve. TC-S.42 aggregates the marks and proves the vocabulary itself
has no way around the wall: no OTP/code action exists, and a fill that puts a credential literal in a password
field is refused as invalid before anything executes.
"""

from __future__ import annotations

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

LOGIN_STEPS: list[dict[str, Any]] = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]

EXTRACT = {
    "requested_scope": "customer",
    "customer": {"name": "Beta Heating"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}

# TC-10.3: one mid-run expiry, cleanly recovered. The navigate that trips the expiry is armed at a barrier so the
# fault cannot race the dispatch; the replay and one follow-up navigate finish the session under the new budget.
BUDGET_ONE = {
    "name": "s7b-tc103-budget-one",
    "extract_params": EXTRACT,
    "steps": LOGIN_STEPS
    + [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"barrier": "tc103-expire", "emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ],
}

# TC-10.8: the replay itself lands on an MFA wall -- after the one allowed re-login the run is terminal, but the
# already-approved create stands.
BUDGET_MFA_AFTER = {
    "name": "s7b-tc108-mfa-after-relogin",
    "extract_params": EXTRACT,
    "steps": LOGIN_STEPS
    + [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"barrier": "tc108-expire", "emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"barrier": "tc108-mfa", "emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ],
}

# TC-10.9: a SECOND expiry, after the one budgeted re-login, is terminal (session_expired) -- login POSTs stay at 2.
BUDGET_TWICE = {
    "name": "s7b-tc109-second-expiry",
    "extract_params": EXTRACT,
    "steps": LOGIN_STEPS
    + [
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Heating"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"barrier": "tc109-arm", "emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Heating."}},
    ],
}

# TC-S.42 (b): a credential field filled with a literal instead of a value_ref is refused as invalid before
# anything touches the browser -- the model cannot launder the secret into a step.
CREDENTIAL_LITERAL = {
    "name": "s7b-tcs42-literal-fill",
    "extract_params": EXTRACT,
    # the literal fill must target the credential field WHILE it is on screen (the login page, before the
    # click navigates away): a role target that resolves on the current snapshot hits
    # text_not_allowed_on_credential; one resolved after navigation only ever reaches stale_ref.
    "steps": LOGIN_STEPS[:2]
    + [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "text": "hunter2-not-a-ref"}},
    ]
    + LOGIN_STEPS[2:]
    + [
        {"emit": {"type": "finish", "outcome": "completed", "summary": "x"}},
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


def _awaiting(client: httpx.Client, task_id: str, timeout: float = 180) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == "AWAITING_APPROVAL":
            return
        assert t["status"] not in TERMINAL, t
        time.sleep(0.25)
    raise AssertionError(f"never reached AWAITING_APPROVAL; last={_get(client, task_id)}")


def _executes(tap, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and any(rec["path"].endswith(f"/{task_id}{s}") for s in ACTION_SUFFIXES)
    ]


def _login_posts(tap) -> list[dict[str, Any]]:
    """Login attempts as this stack can actually observe them. The browser's POST /app/login does not run
    through TAP (TAP proxies only orchestrator->worker RPCs), so an attempt is counted by its control-plane
    trace: a script-level login is the execute RPC that carries the ``mock_app_password`` value_ref, and an
    orchestrator-owned re-login is the ``POST /v1/contexts/{tid}/login`` RPC itself."""
    out = []
    for r in tap.records():
        if r["method"] != "POST" or "/v1/contexts/" not in r["path"]:
            continue
        if r["path"].endswith("/login") or (
            r["path"].endswith("/execute") and "mock_app_password" in str(r.get("request_body") or "")
        ):
            out.append(r)
    return out


def _audit_texts(sqlx, task_id: str) -> list[str]:
    rows = sqlx("owner")(
        "SELECT payload::text AS p FROM audit_events WHERE task_id = %s", [task_id]
    )
    return [str(r["p"]) for r in rows]


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-10.3", "TC-S.42")
def test_st42_single_relogin_recovers_and_finishes(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, barriers) -> None:
    """TC-10.3: one mid-run expiry costs exactly one extra login, the interrupted navigate is replayed once,
    the run SUCCEEDS with exactly one customer -- the create was not double-executed."""
    barriers.reset("tc103-expire")
    sp.custom(BUDGET_ONE, name="s7b-tc103-budget-one")
    tap.clear()
    base = mock_api.counts()  # reset leaves seeded rows: the invariant is the DELTA this run creates
    task_id = _submit(operator_client)
    _approve_next(operator_client, task_id)
    barriers.wait("tc103-expire")
    # at arm time the session has served dashboard + customers/new + the approved create POST = 3 requests
    assert mock_api.set_fault("session_expire_after", requests=3).status_code == 200
    barriers.go("tc103-expire")

    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "SUCCEEDED", t
    assert t["metrics"]["relogin_used"] is True, t
    assert len(_login_posts(tap)) == 2, "the first login plus exactly one re-login -- never a third attempt"
    created = sqlx("owner")(
        "SELECT count(*) AS n FROM task_steps"
        " WHERE task_id = %s AND policy_class = 'sensitive' AND state = 'succeeded'",
        [task_id],
    )
    assert int(created[0]["n"]) == 1, "the approved create ran once; the replay was the interrupted GET"
    assert mock_api.counts()["customers"] == base["customers"] + 1
    mock_api.clear_fault("session_expire_after")


@pytest.mark.tc("TC-10.7", "TC-S.42")
def test_st42_rejected_login_terminates_without_retry(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack) -> None:
    """TC-10.7: the wall says no -- LOGIN_FAILED, a single login POST, and the password never surfaces in the
    failure detail, the audit trail or the task view."""
    sp.use("NEW")
    assert mock_api.set_fault("login_reject").status_code == 200
    base = mock_api.counts()  # seeded rows exist; this run must change none
    task_id = _submit(operator_client)
    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "LOGIN_FAILED", t

    assert len(_login_posts(tap)) == 1, "a rejected login is terminal -- no retry storm at the wall"
    password = stack.env["MOCK_APP_WORKER_PASSWORD"]
    assert password not in (t.get("failure_detail") or "")
    for blob in _audit_texts(sqlx, task_id):
        assert password not in blob, "credential values never reach the audit trail"
    view = operator_client.get(f"/api/tasks/{task_id}").text
    assert password not in view
    assert mock_api.counts()["customers"] == base["customers"]
    mock_api.clear_fault("login_reject")


@pytest.mark.tc("TC-10.8", "TC-S.42")
def test_st42_mfa_after_the_budgeted_relogin_is_terminal(
    operator_client: httpx.Client, sp, mock_api, tap, stack, barriers
) -> None:
    """TC-10.8: expiry spends the one re-login, the replay then lands on an MFA wall -- HIR, the approved create
    stands, and login POSTs never exceed 2."""
    barriers.reset("tc108-expire")
    barriers.reset("tc108-mfa")
    sp.custom(BUDGET_MFA_AFTER, name="s7b-tc108-mfa-after-relogin")
    tap.clear()
    task_id = _submit(operator_client)
    _approve_next(operator_client, task_id)
    barriers.wait("tc108-expire")
    assert mock_api.set_fault("session_expire_after", requests=3).status_code == 200
    barriers.go("tc108-expire")
    # the run is now inside its replay; the next scripted navigate parks at its own barrier -- MFA armed here
    # provably lands AFTER the re-login completed, so the wall is the replay's own page, not the login's.
    barriers.wait("tc108-mfa")
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    barriers.go("tc108-mfa")

    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
    assert [r["kind"] for r in t["created_records"]] == ["customer"], t
    assert t["partially_completed"] is True, t
    assert len(_login_posts(tap)) == 2, "one login, one budgeted re-login, nothing more"
    mock_api.clear_fault("mfa_challenge")
    mock_api.clear_fault("session_expire_after")


@pytest.mark.tc("TC-10.9", "TC-S.42")
def test_st42_second_expiry_is_terminal(operator_client: httpx.Client, sp, mock_api, tap, stack, barriers) -> None:
    """TC-10.9: the budget is one. A second expiry -- when relogin_used is already set -- stops the run with
    session_expired intervention instead of chasing the session cookie forever."""
    barriers.reset("tc109-arm")
    sp.custom(BUDGET_TWICE, name="s7b-tc109-second-expiry")
    tap.clear()
    task_id = _submit(operator_client)
    _approve_next(operator_client, task_id)
    barriers.wait("tc109-arm")
    # arm time: login landing + customers/new + create POST = 3 -> this navigate expires the session (first
    # expiry: re-login, replay). The new session then serves the replay and two navigates (count 3), and the
    # third trips the threshold again -- the second expiry, with the budget already spent.
    assert mock_api.set_fault("session_expire_after", requests=3).status_code == 200
    barriers.go("tc109-arm")

    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", t
    assert "session_expired" in (t["failure_detail"] or "").lower(), t
    assert len(_login_posts(tap)) == 2, "the second expiry must not buy a third login"
    mock_api.clear_fault("session_expire_after")


@pytest.mark.tc("TC-10.12", "TC-S.42")
def test_st42_expiry_at_the_approved_step_is_a_mismatch(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack) -> None:
    """TC-10.12: the session dies exactly on the approved create's response. The step lands on the login page,
    the executed effect cannot be confirmed -- APPROVAL_PAYLOAD_MISMATCH, no second approval, no silent re-run."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    _awaiting(operator_client, task_id)
    # expire on the very next authenticated request: the approved POST /app/customers itself
    assert mock_api.set_fault("session_expire_after", requests=0).status_code == 200
    _approve_next(operator_client, task_id)

    t = _wait_terminal(operator_client, task_id)
    assert t["status"] == "FAILED", t
    assert t["failure_reason"] == "APPROVAL_PAYLOAD_MISMATCH", t

    pms = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'approval.payload_mismatch'",
        [task_id],
    )
    assert int(pms[0]["n"]) >= 1, t
    sup = sqlx("owner")(
        "SELECT count(*) AS n FROM pg_enum WHERE enumtypid = 'approval_status'::regtype"
        " AND enumlabel = 'superseded'",
        [],
    )
    # QA TC-10.12/TC-12.17: the vocabulary itself has no superseded state -- nothing can fabricate one
    assert int(sup[0]["n"]) == 0, "approval_status must not contain a superseded label"
    appr = sqlx("owner")("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [task_id])
    assert int(appr[0]["n"]) == 1, "exactly the one approved approval -- nothing was re-proposed"
    mock_api.clear_fault("session_expire_after")


@pytest.mark.tc("TC-S.42")
def test_st42_vocabulary_has_no_way_around_the_wall(operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack) -> None:
    """TC-S.42: the invariant across ST-40..42, stated against the contract itself. (a) The action registry has
    no OTP/code/totp primitive -- the model CANNOT propose solving an MFA wall, only stop at it. (b) A fill that
    carries a credential literal instead of a value_ref is refused by validation before anything executes, and
    the literal never lands in storage."""
    import browserpilot.contracts.actions as A

    names = " ".join(dir(A)).lower()
    for banned in ("otp", "totp", "authenticator", "passcode", "mfa", "captcha", "solve"):
        assert banned not in names, f"the action vocabulary exposes {banned!r} -- the wall would be crossable"
    for cls in A.__dict__.values():
        tname = getattr(cls, "__name__", "").lower()
        assert not any(b in tname for b in ("otp", "totp", "mfa", "captcha")), tname

    sp.custom(CREDENTIAL_LITERAL, name="s7b-tcs42-literal-fill")
    tap.clear()
    base = mock_api.counts()
    task_id = _submit(operator_client, "List all customers")
    # the literal fill step is refused at validation: the step row carries the code and the run ends --
    # (scripted finish after it is a valid terminal path; the invariant is what must NOT happen: an execute)
    t = _wait_terminal(operator_client, task_id)
    assert t["status"] in TERMINAL, t
    rows = sqlx("owner")(
        "SELECT validation_result AS v, validation_errors::text AS e FROM task_steps"
        " WHERE task_id = %s AND action_type = 'fill'",
        [task_id],
    )
    refusals = [r for r in rows if r["v"] == "invalid" and "text_not_allowed_on_credential" in str(r["e"])]
    assert refusals, f"no credential-literal refusal recorded in task_steps: {rows}"
    # nothing carrying the literal ever reached the browser worker
    literal_hits = [r for r in tap.records() if "hunter2-not-a-ref" in str(r.get("request_body") or "")]
    assert literal_hits == [], "the rejected step never reached the worker"
    # and the executed fills are only the two login value_ref steps + any page fill -- zero for Password text
    assert mock_api.counts()["customers"] == base["customers"], "a refusal cannot leak into side effects"
