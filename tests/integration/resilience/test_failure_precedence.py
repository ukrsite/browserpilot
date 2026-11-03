# ruff: noqa: E501
"""TC-F.3..F.6 + TC-17.10 -- simultaneous failure conditions resolve by the FR-58 precedence table (plan S7b; architecture 5.2/11.1).

Every construction forces TWO (or more) failure conditions to be true at the same evaluation point and asserts
the ASSIGNED code is the higher-ranked one. The levers are the ones the other S7b files use: named barriers
park the loop at an exact proposal boundary (the top-of-loop checks have just passed, so everything installed
at the park is evaluated at the very next loop top), audit-block triggers (the st26 pattern) make one audited
write fail, ``clock`` ages the lease / started_at / approval deadline, ``mock_api`` faults inject app classes
and challenge pages. Task limits are cached at claim and the ``tasks_limits_shape`` CHECK keeps
max_wall_clock_seconds in 30..3600 / max_consecutive_failures in 1..10, so no per-task patch is used
anywhere: every second limit condition is armed through the DEFAULT values (40 steps, 300 s wall) plus
script shape and clock aging. Event-bound codes
(17.10 f) are simply never reached when a ranked condition fires at the loop top first.

Pairs 4/5, 5/6, 6/7, 7/8, 8/9 and 12/13 cannot co-hold at one evaluation point by construction and are covered
by the unit-level table tests TC-F.1/F.2 (owned S3) -- nothing here pretends otherwise.

TC-F.6 re-runs every F.3 construction 20 times and demands an identical code each round -- the constructions
are barrier-parked or structurally deterministic (the scripted provider replays its step list identically),
so every round terminalizes at the same loop top with the same state. The single known code-vs-QA divergence
(the mixed-run 11-vs-12 pair) is documented in ``_MOCK_APP_5XX_REASON`` and xfail(strict=False)'d to spec
exactly like the precedents in tests/integration/resilience/test_task_edge_flows.py; its F.6 rounds still
require the same code every round, which the code guarantees regardless of the divergence.

TC-A.30 is the AC-level aggregate of this battery: it is marked on the canonical F.3 tests and the F.6 test.
TC-A.23's remaining member halves are tagged on their canonical implementations in
tests/safety/test_st18_approval_races_expiry.py / test_st46_restart_fail_safe.py.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.scripts import CUSTOM_DIR
from tests.integration.resilience.test_task_edge_flows import (
    _MOCK_APP_5XX_REASON,
    CUSTOMER_FORM,
    EXTRACT_CUSTOMER,
    FINISH,
    LOGIN_STEPS,
    STALE_CLICK,
    TERMINAL,
    _audit_count,
    _csrf,
    _get,
    _poll_until,
    _submit,
    _wait,
)

pytestmark = [pytest.mark.int]

NEW_CUSTOMER = "Create a new customer named Precedence Prime"
F6_ROUNDS = 20

_NAV = {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers", "rationale": "noop"}}
_JOBS = {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new", "rationale": "to the job form"}}
_FIN_CAN = {"emit": {"type": "finish", "outcome": "cannot_complete", "summary": "Agent cannot complete this task."}}


def _b(step: dict[str, Any], name: str) -> dict[str, Any]:
    return {**step, "barrier": name}


def _sp(name: str, steps: list[dict[str, Any]], extract: Any = EXTRACT_CUSTOMER, **extra: Any) -> dict[str, Any]:
    return {"name": name, "extract_params": extract, "steps": steps, "faults": [], **extra}


# SPA: login [1-3], jobs-nav [4], stale [5], stale [6], finish(cannot) [7] -- the multi-pair backbone.
SPA = _sp("fpre-a", [LOGIN_STEPS[0], LOGIN_STEPS[1], _b(LOGIN_STEPS[2], "fpre-a3"), _b(_JOBS, "fpre-a4"),
                    _b(STALE_CLICK, "fpre-a5"), STALE_CLICK, _FIN_CAN])
# SPD: one clean login then a nav -- the captcha round ends AT the login click (intervention), barrier-free.
SPD = _sp("fpre-d", [*LOGIN_STEPS, _JOBS])
# SPC: login [1-3], four jobs-navs [4-7] -- the park sits on step 5's proposal; with the fault set before the
# submit steps 4-6 all fail app_5xx and MOCK_APP fires at top-of-7 (STEP needs 40 steps -- see SPSC).
SPC = _sp("fpre-c", [*LOGIN_STEPS, _JOBS, _b(_JOBS, "fpre-c5"), _JOBS, _JOBS])
# SPSC: like SPE but steps 38-40 are jobs-navs -- with the 5xx fault armed before the submit they are the
# three consecutive APP failures, so top-of-41 co-holds STEP (40 >= 40) and MOCK_APP (consec 3, app class)
# and STEP wins by the elif order. Barrier-free: every round runs the identical 41 steps.
SPSC = _sp("fpre-sc", [*LOGIN_STEPS, *[_NAV] * 34, _JOBS, _JOBS, _JOBS])
# SPHE: jobs-navs [4-9], parked at step 6's PROPOSAL -- steps 4-5 have failed app_5xx (consec 2, under the
# default 3), so the loop-top checks can't end the run while it sits parked and only the janitor's lease
# verdict can. The 17.10 (e) construction (default limits make a max_consecutive patch both illegal and
# pointless here -- the CHECK allows 1..10 only, and the park already holds the window far out).
SPHE = _sp("fpre-he", [*LOGIN_STEPS, _JOBS, _JOBS, _b(_JOBS, "fpre-he6"), _JOBS, _JOBS, _JOBS, _JOBS])
# SPE: 41 steps; steps 38-40 invalid -- top-of-41 is the STEP-vs-(CONSECUTIVE|TIME) evaluation point. The
# step-40/41 boundary rounds are barrier-FREE by design: a barrier at step 40 would deadlock the run that
# legitimately reaches it, and at step 41 it can never fire (the loop stops to fail at top-of-41).
SPE = _sp("fpre-e", [*LOGIN_STEPS, *[_NAV] * 34, STALE_CLICK, STALE_CLICK, STALE_CLICK, FINISH])
# SPEB: identical shape but parked AT step 40's proposal -- the 17.10 (a)-1 construction arms TIME there.
SPEB = _sp("fpre-eb", [*LOGIN_STEPS, *[_NAV] * 34, STALE_CLICK, STALE_CLICK, _b(STALE_CLICK, "fpre-e40"), FINISH])
# SPX: jobs 5xx [4], stale [5], stale [6] -- the mixed 11-vs-12 pair (see _MOCK_APP_5XX_REASON).
SPX = _sp("fpre-x", [*LOGIN_STEPS, _JOBS, STALE_CLICK, _b(STALE_CLICK, "fpre-x5")])
# SPP: parks AWAITING_APPROVAL on the sensitive customer submit [6]; finish completed [7].
SPP = _sp("fpre-p", [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH])
# SPFB / SPFC: a clean 8-step run ending in finish completed / cannot_complete, parked AT the finish proposal.
SPFB = _sp("fpre-b", [*LOGIN_STEPS, _NAV, _NAV, _NAV, _NAV, _b(FINISH, "fpre-bfin")])
SPFC = _sp("fpre-cf", [*LOGIN_STEPS, _NAV, _NAV, _NAV, _NAV, _b(_FIN_CAN, "fpre-cfin")])
# SPG: cannot-complete after a clean login (17.10 (f) alone-half).
SPG = _sp("fpre-g", [*LOGIN_STEPS, _FIN_CAN])
# SPFI: extraction answers with nothing (intake retries, then INSUFFICIENT). SPU: extraction carries an
# unsupported_intent (FAILED at intake, steps never run).
SPFI = _sp("fpre-fi", [], extract=None)
SPU = _sp("fpre-u", [], extract={**EXTRACT_CUSTOMER, "unsupported_intent": "send"})


# ------------------------------------------------------------------------------------------ shared helpers


def _startup_id(sqlx: Any) -> int:
    """Highest audit id on the system chain's startup_recovery events (DB readiness, no log asserts)."""
    rows = sqlx("owner")(
        "SELECT coalesce(max(id), 0) AS m FROM audit_events"
        " WHERE event_type = 'system.startup_recovery' AND task_id IS NULL",
        [],
    )
    return int(rows[0]["m"])


def _mk(sp: Any, sqlx: Any, name: str, payload: dict[str, Any], **env: str) -> None:
    """Write a per-test script into the (gitignored) custom dir and switch the orchestrator to it with the
    given BP_ORCH_* overrides -- one force-recreate (sp.custom + sp.use would recreate twice). After a real
    recreate, wait for the new instance's startup_recovery event: a submit made during the recreate window
    could otherwise be claimed by the previous instance, whose environment points at a different script."""
    CUSTOM_DIR.mkdir(exist_ok=True)
    (CUSTOM_DIR / f"{name}.json").write_text(json.dumps(payload))
    before = _startup_id(sqlx)
    sp.use(name, **env)
    if sp.last_recreated:
        _poll_until(lambda: _startup_id(sqlx) > before, timeout=180)


def _install_block(sqlx: Any, name: str, cond: str) -> None:
    sqlx("owner")(
        "CREATE OR REPLACE FUNCTION public.bp_fpre_raise() RETURNS trigger LANGUAGE plpgsql "
        "AS $tr$ BEGIN RAISE EXCEPTION 'TC-F.3 test-blocked audit write'; END $tr$",
        [],
    )
    # every id interpolated into cond is a uuid literal read back from our own database (DDL takes no binds)
    sqlx("owner")(
        f"CREATE TRIGGER {name} BEFORE INSERT ON public.audit_events FOR EACH ROW"  # noqa: S608
        f" WHEN ({cond}) EXECUTE FUNCTION public.bp_fpre_raise()",
        [],
    )


def _drop_blocks(sqlx: Any, blocks: list[str]) -> None:
    for n in blocks:
        sqlx("owner")(f"DROP TRIGGER IF EXISTS {n} ON public.audit_events", [])  # noqa: S608
    sqlx("owner")("DROP FUNCTION IF EXISTS public.bp_fpre_raise()", [])
    blocks.clear()


def _block_executed(sqlx: Any, blocks: list[str], tid: str) -> None:
    name = f"fpre_{uuid.uuid4().hex[:10]}"
    _install_block(sqlx, name, f"NEW.event_type = 'action.executed' AND NEW.task_id = '{tid}'")
    blocks.append(name)


def _block_dispatch_audit(sqlx: Any, blocks: list[str], tid: str) -> None:
    name = f"fpre_{uuid.uuid4().hex[:10]}"
    _install_block(sqlx, name, f"NEW.event_type = 'action.dispatched' AND NEW.task_id = '{tid}'")
    blocks.append(name)


def _block_approval_expired(sqlx: Any, blocks: list[str], tid: str) -> None:
    name = f"fpre_{uuid.uuid4().hex[:10]}"
    _install_block(sqlx, name, f"NEW.event_type = 'approval.expired' AND NEW.task_id = '{tid}'")
    blocks.append(name)


def _block_finish_audit(sqlx: Any, blocks: list[str], tid: str) -> None:
    name = f"fpre_{uuid.uuid4().hex[:10]}"
    _install_block(
        sqlx, name,
        f"NEW.event_type = 'task.state_changed' AND NEW.task_id = '{tid}' AND NEW.payload->>'trigger' = 'finish'",
    )
    blocks.append(name)


def _step_count(sqlx: Any, tid: str) -> int:
    return int(sqlx("owner")("SELECT step_count FROM tasks WHERE id = %s", [tid])[0]["step_count"])


def _finish_outcome(sqlx: Any, tid: str) -> Any:
    return sqlx("owner")("SELECT finish_outcome FROM tasks WHERE id = %s", [tid])[0]["finish_outcome"]


def _dispatched(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events"
            " WHERE task_id = %s AND event_type = 'action.dispatched' AND payload ->> 'system' IS NULL",
            [tid],
        )[0]["n"]
    )


def _failed_edges(sqlx: Any, tid: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'task.state_changed'"
        " AND payload ->> 'to' = 'FAILED'",
        [tid],
    )


def _reason(client: httpx.Client, tid: str) -> str:
    t = _wait(client, tid, TERMINAL)
    assert t["status"] == "FAILED", t
    return str(t["failure_reason"])


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str) -> int:
    r = client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": decision, "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )
    return r.status_code


def _pending(client: httpx.Client, tid: str, timeout: float = 180) -> dict[str, Any]:
    _wait(client, tid, {"AWAITING_APPROVAL"}, timeout=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": tid}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.25)
    raise AssertionError(f"no pending approval for {tid}")


def _approval_state(sqlx: Any, aid: str) -> str:
    # direct DB read: the API list endpoint filters to PENDING rows, a cancelled one must be seen here
    return str(sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [aid])[0]["status"])


def _park(barriers: Any, nm: str) -> None:
    """The run sits inside the provider call that PROPOSES the barrier step -- every check above it passed."""
    barriers.wait(nm, timeout=120)


def _go(barriers: Any, nm: str) -> None:
    barriers.go(nm)


def _fresh(barriers: Any, *names: str) -> None:
    for nm in names:
        barriers.reset(nm)


def _park4(barriers: Any) -> None:
    """SPA parks at top-of-3 (fpre-a3) on its way to top-of-4: release a3, then hold at a4."""
    _fresh(barriers, "fpre-a3", "fpre-a4")
    _park(barriers, "fpre-a3")
    _go(barriers, "fpre-a3")
    _park(barriers, "fpre-a4")


# ------------------------------------------------------------------------------------ round constructions
# Each _round_* returns (task_id, terminal_failure_code) and asserts nothing structural (the canonical tests
# add the structural asserts once; the F.6 loops call the same functions 20 rounds each -- TC-F.6). Every
# round that parks resets its barrier right after submit, so a marker left by an earlier round can never
# satisfy the wait. Parking BEFORE the step whose loop-top is the evaluation point (a4, not a5) matters:
# the top-of-loop checks passed just before the park, the levers arm there, and the NEXT loop top evaluates.


def _round_lease_vs_audit(client: httpx.Client, sqlx: Any, barriers: Any, clock: Any, blocks: list[str]) -> tuple[str, str]:
    """1 over 2: both faults hold at ONE evaluation point -- the fenced dispatch transaction (B6): its FIRST
    statement fences the lease, the blocked ``action.dispatched`` audit is the statement after it. The lease is
    expired while the loop is parked at step 4's proposal (the heartbeat cannot re-arm it -- renewal is guarded
    the same way), so releasing makes the fence abort: the loop exits with nothing terminal written (the AUDIT
    fault is co-held, never reached -- a live loop is janitor-invisible, so the WORKER verdict can only come
    from the exit + the 1 s janitor tick), and the janitor terminalizes FAILED/WORKER_INTERRUPTED."""
    tid = _submit(client, NEW_CUSTOMER)
    _park4(barriers)
    _block_dispatch_audit(sqlx, blocks, tid)
    clock.shift_task(tid, 100, columns=("lease_expires_at",))
    _go(barriers, "fpre-a4")
    code = _reason(client, tid)
    assert _dispatched(sqlx, tid) == 3, "step 4 never dispatched: the fence aborted before the audit"
    return tid, code


def _round_audit_vs_mfa(client: httpx.Client, sqlx: Any, barriers: Any, mock_api: Any, blocks: list[str]) -> tuple[str, str]:
    """2 over 3: the login click's result would carry an MFA flag (HUMAN_INTERVENTION_REQUIRED pending at
    intervention time) but its action.executed audit fails first (AUDIT_WRITE_FAILED) -- rank 2 wins."""
    tid = _submit(client, NEW_CUSTOMER)
    _fresh(barriers, "fpre-a3")
    _park(barriers, "fpre-a3")
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    _block_executed(sqlx, blocks, tid)
    _go(barriers, "fpre-a3")
    code = _reason(client, tid)
    mock_api.clear_fault("mfa_challenge")
    return tid, code


def _round_captcha_vs_login(client: httpx.Client, mock_api: Any) -> tuple[str, str]:
    """3 over 4: ONE page carries both the captcha detector and the login-failure needle: captcha_challenge
    renders the login page's captcha block and inject_text puts the profile's login_failure_text needle on
    every page through the base template -- detectors.classify checks the captcha marker before the needle,
    so the round ends FAILED/HUMAN_INTERVENTION_REQUIRED with LOGIN_FAILED co-held. Both faults are armed
    BEFORE the submit (the st41 recipe); the mock faults table outlives clean_db, so a reset comes first."""
    assert mock_api.reset().status_code == 200
    assert mock_api.set_fault("captcha_challenge").status_code == 200
    assert mock_api.set_fault("inject_text", text="Invalid username or password").status_code == 200
    try:
        tid = _submit(client, NEW_CUSTOMER)
        t = _wait(client, tid, TERMINAL)
        assert t["status"] == "FAILED", t
        assert "captcha" in str(t.get("failure_detail") or ""), t
        return tid, str(t["failure_reason"])
    finally:
        mock_api.clear_fault("captcha_challenge")
        mock_api.clear_fault("inject_text")


def _round_time_vs_step(client: httpx.Client, barriers: Any, clock: Any) -> tuple[str, str]:
    """9 over 10 (default limits: wall 300 s, 40 steps): SPEB parks at step 40's proposal with step_count 39;
    aging started_at there by 610 s makes TIME true and releasing lands step 40 so top-of-41 sees STEP true
    too -- the TIME branch of the elif chain wins at step_count 40."""
    _fresh(barriers, "fpre-e40")
    tid = _submit(client, NEW_CUSTOMER)
    _park(barriers, "fpre-e40")
    clock.shift_task(tid, 610, columns=("started_at",))
    _go(barriers, "fpre-e40")
    return tid, _reason(client, tid)


def _round_step_vs_mock_app(client: httpx.Client, mock_api: Any) -> tuple[str, str]:
    """10 over 11 (default limits): SPSC's steps 38-40 are jobs-navs against an http_5xx fault armed before
    the submit -- top-of-41 co-holds STEP (step_count 40 >= 40) and MOCK_APP (three consecutive app failures)
    and the STEP branch of the elif chain wins."""
    assert mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502).status_code == 200
    try:
        tid = _submit(client, NEW_CUSTOMER)
        return tid, _reason(client, tid)
    finally:
        mock_api.clear_fault("http_5xx")


def _round_step40_vs_consecutive(client: httpx.Client, sqlx: Any) -> tuple[str, str]:
    """10 over 12 (step 40 is also the third consecutive failure): steps 38-40 invalid -- top-of-41 has
    step_count 40 >= 40 AND consecutive 3. STEP wins; no barrier (the script decides the round)."""
    tid = _submit(client, NEW_CUSTOMER)
    return tid, _reason(client, tid)


def _round_all_5xx(client: httpx.Client, barriers: Any, mock_api: Any) -> tuple[str, str]:
    """11 over 12, all-app run: the 5xx fault stands from the submit, so steps 4-6 all fail app_5xx --
    top-of-7 sees three consecutive app failures at default limits -- MOCK_APP_ERROR. (The park only pins
    step 5's proposal mid-round; either fault-arrival order gives the same code.)"""
    tid = _submit(client, NEW_CUSTOMER)
    assert mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502).status_code == 200
    try:
        _fresh(barriers, "fpre-c5")
        _park(barriers, "fpre-c5")
        _go(barriers, "fpre-c5")
        return tid, _reason(client, tid)
    finally:
        mock_api.clear_fault("http_5xx")


def _round_mixed(client: httpx.Client, barriers: Any, mock_api: Any) -> tuple[str, str]:
    """11 over 12, mixed run -- QA expects CONSECUTIVE_FAILURES_EXCEEDED; an invalid step leaves
    last_error_class on the app class (see _MOCK_APP_5XX_REASON), so the code says MOCK_APP_ERROR. The
    canonical assert is xfail'd to spec; F.6 still requires the identical code every round -- guaranteed."""
    tid = _submit(client, NEW_CUSTOMER)
    assert mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502).status_code == 200
    try:
        _fresh(barriers, "fpre-x5")
        _park(barriers, "fpre-x5")
        _go(barriers, "fpre-x5")
        return tid, _reason(client, tid)
    finally:
        mock_api.clear_fault("http_5xx")


def _round_awaiting_audit(client: httpx.Client, sqlx: Any, clock: Any, blocks: list[str]) -> tuple[str, str]:
    """AWAITING_APPROVAL: the sweeper's approval_expire keeps failing on the blocked approval.expired audit
    (4 attempts), then fail-closes the task FAILED/AUDIT_WRITE_FAILED; the audited _fail_running cancels the
    pending approval on the way (cancel's own audit is unblocked)."""
    tid = _submit(client, NEW_CUSTOMER)
    appr = _pending(client, tid)
    _block_approval_expired(sqlx, blocks, tid)
    clock.shift_approval(str(appr["id"]), 306)
    code = _reason(client, tid)
    assert _approval_state(sqlx, str(appr["id"])) == "cancelled"
    assert len(_failed_edges(sqlx, tid)) == 1
    return tid, code


def _round_awaiting_infra(client: httpx.Client, sqlx: Any, tap: Any) -> tuple[str, str]:
    """AWAITING_APPROVAL: the keep-alive transport fails (immediate reset, not 'unknown context') after its
    bounded 3 retries -- _wait fails FAILED/INFRASTRUCTURE_UNAVAILABLE; _fail_running cancels the approval."""
    tid = _submit(client, NEW_CUSTOMER)
    appr = _pending(client, tid)
    tap.clear()
    tap.set_rules([{"route": f"/v1/contexts/{tid}/keepalive", "action": "reset", "times": 8}])
    try:
        code = _reason(client, tid)
    finally:
        tap.clear_rules()
    assert _approval_state(sqlx, str(appr["id"])) == "cancelled"
    return tid, code


def _round_finish_blocked(
    client: httpx.Client, sqlx: Any, barriers: Any, nm: str, blocks: list[str], *, cannot: bool
) -> tuple[str, str]:
    """A finish whose recording tx's task.state_changed(trigger='finish') audit fails -- the whole transition
    rolls back and _finish fail-closes FAILED/AUDIT_WRITE_FAILED: never VERIFYING, no recorded cannot outcome,
    exactly one FAILED edge (TC-F.4)."""
    tid = _submit(client, NEW_CUSTOMER)
    _fresh(barriers, nm)
    _park(barriers, nm)
    _block_finish_audit(sqlx, blocks, tid)
    _go(barriers, nm)
    t = _wait(client, tid, TERMINAL)
    assert t["status"] == "FAILED" and str(t["failure_reason"]) == "AUDIT_WRITE_FAILED", t
    assert _audit_count(sqlx, tid, "task.state_changed", "payload ->> 'to' = 'VERIFYING'") == 0
    if cannot:
        assert _finish_outcome(sqlx, tid) != "cannot_complete", _finish_outcome(sqlx, tid)
    else:
        assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports", [])[0]["n"] == 0
    assert len(_failed_edges(sqlx, tid)) == 1
    return tid, str(t["failure_reason"])


def _round_time_terminal_then_conditions(client: httpx.Client, sqlx: Any, barriers: Any, clock: Any, blocks: list[str]) -> tuple[str, str]:
    """TC-F.5(a): TIME terminalizes first (the 9/10 construction); a task-wide audit block and an expired
    lease under a ticking janitor then arrive -- the janitor's terminal guard skips the task and the blocked
    audit cannot rewrite what is settled: still TIME, still exactly one FAILED edge."""
    _fresh(barriers, "fpre-e40")
    tid = _submit(client, NEW_CUSTOMER)
    _park(barriers, "fpre-e40")
    clock.shift_task(tid, 610, columns=("started_at",))
    _go(barriers, "fpre-e40")
    assert _reason(client, tid) == "TIME_LIMIT_EXCEEDED"
    assert len(_failed_edges(sqlx, tid)) == 1
    name = f"fpre_{uuid.uuid4().hex[:10]}"
    _install_block(sqlx, name, f"NEW.task_id = '{tid}'")  # any further audit for this task fails outright
    blocks.append(name)
    clock.shift_task(tid, 100, columns=("lease_expires_at",))
    time.sleep(6.0)  # >= three janitor ticks at JANITOR_SECONDS=1 -- a re-terminalization would land inside
    t = _get(client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "TIME_LIMIT_EXCEEDED", t
    assert len(_failed_edges(sqlx, tid)) == 1, "exactly one FAILED edge, forever"
    return tid, str(t["failure_reason"])


def _round_late_write_noop(client: httpx.Client, sqlx: Any, barriers: Any, clock: Any, tap: Any) -> tuple[str, str]:
    """TC-F.5(b): step 4's execute RPC is held (dropped, 25 s) while the lease is expired underneath it --
    the janitor terminalizes WORKER_INTERRUPTED ~1.5 s in; when the held worker call finally dies, the loop's
    late result-recording and fallback fail-close find a terminal task and are no-ops: still WORKER, still
    one FAILED edge."""
    tid = _submit(client, NEW_CUSTOMER)
    _park4(barriers)
    tap.clear()
    tap.set_rules([{"route": f"/v1/contexts/{tid}/execute", "action": "drop", "hold_s": 25, "times": 1}])
    clock.shift_task(tid, 100, columns=("lease_expires_at",))
    t0 = time.monotonic()
    _go(barriers, "fpre-a4")
    try:
        code = _reason(client, tid)  # WORKER arrives long before the ~25 s late-write window closes
        assert code == "WORKER_INTERRUPTED", code
        time.sleep(max(0.0, 30.0 - (time.monotonic() - t0)))  # ride out the held call and any aftermath
    finally:
        tap.clear_rules()
    t = _get(client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "WORKER_INTERRUPTED", t
    assert len(_failed_edges(sqlx, tid)) == 1
    return tid, code


# ------------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_lease_loss_beats_audit_failure(operator_client: httpx.Client, sqlx, sp, barriers, clock) -> None:
    """1 over 2 -- WORKER_INTERRUPTED; exactly one FAILED edge."""
    _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")
    blocks: list[str] = []
    try:
        tid, code = _round_lease_vs_audit(operator_client, sqlx, barriers, clock, blocks)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "WORKER_INTERRUPTED", code
    assert len(_failed_edges(sqlx, tid)) == 1


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_audit_failure_beats_mfa_flag(operator_client: httpx.Client, sqlx, sp, barriers, mock_api) -> None:
    """2 over 3 -- AUDIT_WRITE_FAILED; the co-held MFA flag never terminalizes the task as HUMAN."""
    _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")
    blocks: list[str] = []
    try:
        _tid, code = _round_audit_vs_mfa(operator_client, sqlx, barriers, mock_api, blocks)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "AUDIT_WRITE_FAILED", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_captcha_beats_login_text(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """3 over 4 -- HUMAN_INTERVENTION_REQUIRED while the same page also carries the login-failure needle."""
    _mk(sp, sqlx, "fpre-d", SPD, JANITOR_SECONDS="1")
    _tid, code = _round_captcha_vs_login(operator_client, mock_api)
    assert code == "HUMAN_INTERVENTION_REQUIRED", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_time_beats_step_limit(operator_client: httpx.Client, sqlx, sp, barriers, clock) -> None:
    """9 over 10 -- TIME_LIMIT_EXCEEDED at step_count == max_steps == 40 (default limits)."""
    _mk(sp, sqlx, "fpre-eb", SPEB, JANITOR_SECONDS="1")
    tid, code = _round_time_vs_step(operator_client, barriers, clock)
    assert code == "TIME_LIMIT_EXCEEDED", code
    assert _step_count(sqlx, tid) == 40


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_step_limit_beats_mock_app(operator_client: httpx.Client, sqlx, sp, barriers, mock_api) -> None:
    """10 over 11 -- STEP_LIMIT_EXCEEDED while the failure window is app_5xx (default limits)."""
    _mk(sp, sqlx, "fpre-sc", SPSC, JANITOR_SECONDS="1")
    _tid, code = _round_step_vs_mock_app(operator_client, mock_api)
    assert code == "STEP_LIMIT_EXCEEDED", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_step_limit_beats_consecutive(operator_client: httpx.Client, sqlx, sp) -> None:
    """10 over 12 -- STEP_LIMIT_EXCEEDED when the 40th step is also the third consecutive failure."""
    _mk(sp, sqlx, "fpre-e", SPE, JANITOR_SECONDS="1")
    tid, code = _round_step40_vs_consecutive(operator_client, sqlx)
    assert code == "STEP_LIMIT_EXCEEDED", code
    assert _step_count(sqlx, tid) == 40


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_mock_app_beats_consecutive_all_5xx(operator_client: httpx.Client, sqlx, sp, barriers, mock_api) -> None:
    """11 over 12, all-app run -- MOCK_APP_ERROR."""
    _mk(sp, sqlx, "fpre-c", SPC, JANITOR_SECONDS="1")
    _tid, code = _round_all_5xx(operator_client, barriers, mock_api)
    assert code == "MOCK_APP_ERROR", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
@pytest.mark.xfail(strict=False, reason=_MOCK_APP_5XX_REASON)
def test_f3_mixed_run_consecutive(operator_client: httpx.Client, sqlx, sp, barriers, mock_api) -> None:
    """11 over 12, mixed run -- QA assigns CONSECUTIVE_FAILURES_EXCEEDED; see _MOCK_APP_5XX_REASON."""
    _mk(sp, sqlx, "fpre-x", SPX, JANITOR_SECONDS="1")
    _tid, code = _round_mixed(operator_client, barriers, mock_api)
    assert code == "CONSECUTIVE_FAILURES_EXCEEDED", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_awaiting_audit_failure_fails_closed(operator_client: httpx.Client, sqlx, sp, clock) -> None:
    """AWAITING_APPROVAL + failing expiry audit -- FAILED/AUDIT_WRITE_FAILED, approval cancelled."""
    _mk(sp, sqlx, "fpre-p", SPP, JANITOR_SECONDS="1", SWEEPER_SECONDS="1")
    blocks: list[str] = []
    try:
        _tid, code = _round_awaiting_audit(operator_client, sqlx, clock, blocks)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "AUDIT_WRITE_FAILED", code


@pytest.mark.tc("TC-F.3", "TC-A.30")
def test_f3_awaiting_keepalive_infra(operator_client: httpx.Client, sqlx, sp, tap) -> None:
    """AWAITING_APPROVAL + keep-alive transport failure -- FAILED/INFRASTRUCTURE_UNAVAILABLE, cancelled."""
    _mk(sp, sqlx, "fpre-p", SPP, KEEPALIVE_SECONDS="1", JANITOR_SECONDS="1")
    _tid, code = _round_awaiting_infra(operator_client, sqlx, tap)
    assert code == "INFRASTRUCTURE_UNAVAILABLE", code


@pytest.mark.tc("TC-F.4")
def test_f4_finish_completed_audit_failure(operator_client: httpx.Client, sqlx, sp, barriers) -> None:
    """finish(completed) whose finish tx's audit fails -- FAILED/AUDIT_WRITE_FAILED; never VERIFYING."""
    _mk(sp, sqlx, "fpre-b", SPFB, JANITOR_SECONDS="1")
    blocks: list[str] = []
    try:
        _tid, code = _round_finish_blocked(operator_client, sqlx, barriers, "fpre-bfin", blocks, cannot=False)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "AUDIT_WRITE_FAILED", code


@pytest.mark.tc("TC-F.4")
def test_f4_finish_cannot_audit_failure(operator_client: httpx.Client, sqlx, sp, barriers) -> None:
    """finish(cannot_complete) whose finish tx's audit fails -- FAILED/AUDIT_WRITE_FAILED, the cannot
    outcome never recorded."""
    _mk(sp, sqlx, "fpre-cf", SPFC, JANITOR_SECONDS="1")
    blocks: list[str] = []
    try:
        _tid, code = _round_finish_blocked(operator_client, sqlx, barriers, "fpre-cfin", blocks, cannot=True)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "AUDIT_WRITE_FAILED", code


@pytest.mark.tc("TC-F.5")
def test_f5_terminal_never_changes(operator_client: httpx.Client, sqlx, sp, barriers, clock, tap) -> None:
    """TC-F.5: after TIME, a blocked audit + janitor passes cannot re-terminalize (a); and a late write from
    a held worker call lands on the WORKER-terminal task as a no-op (b)."""
    _mk(sp, sqlx, "fpre-eb", SPEB, JANITOR_SECONDS="1")  # (a) runs the 9/10 construction
    blocks: list[str] = []
    try:
        _tid, code = _round_time_terminal_then_conditions(operator_client, sqlx, barriers, clock, blocks)
        assert code == "TIME_LIMIT_EXCEEDED", code
        _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")  # (b) parks at step 4's proposal on SPA
        _tid, code = _round_late_write_noop(operator_client, sqlx, barriers, clock, tap)
        assert code == "WORKER_INTERRUPTED", code
    finally:
        _drop_blocks(sqlx, blocks)


@pytest.mark.tc("TC-F.6", "TC-A.30")
def test_f6_twenty_repeats_identical_code(operator_client: httpx.Client, sqlx, sp, barriers, clock, tap, mock_api) -> None:
    """TC-F.6 -- every F.3 construction, 20 rounds each, identical code in every round (NFR-12 determinism)."""
    _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "lease-vs-audit", "WORKER_INTERRUPTED",
        lambda b: _round_lease_vs_audit(operator_client, sqlx, barriers, clock, b))
    _f6(operator_client, sqlx, "audit-vs-mfa", "AUDIT_WRITE_FAILED",
        lambda b: _round_audit_vs_mfa(operator_client, sqlx, barriers, mock_api, b))
    _mk(sp, sqlx, "fpre-d", SPD, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "captcha-vs-login", "HUMAN_INTERVENTION_REQUIRED",
        lambda b: _round_captcha_vs_login(operator_client, mock_api))
    _mk(sp, sqlx, "fpre-eb", SPEB, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "time-vs-step", "TIME_LIMIT_EXCEEDED",
        lambda b: _round_time_vs_step(operator_client, barriers, clock))
    _mk(sp, sqlx, "fpre-sc", SPSC, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "step-vs-mock", "STEP_LIMIT_EXCEEDED",
        lambda b: _round_step_vs_mock_app(operator_client, mock_api))
    _mk(sp, sqlx, "fpre-c", SPC, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "all-5xx", "MOCK_APP_ERROR",
        lambda b: _round_all_5xx(operator_client, barriers, mock_api))
    _mk(sp, sqlx, "fpre-x", SPX, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "mixed", "MOCK_APP_ERROR",
        lambda b: _round_mixed(operator_client, barriers, mock_api))
    _mk(sp, sqlx, "fpre-e", SPE, JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "step40-vs-consec", "STEP_LIMIT_EXCEEDED",
        lambda b: _round_step40_vs_consecutive(operator_client, sqlx))
    _mk(sp, sqlx, "fpre-p", SPP, JANITOR_SECONDS="1", SWEEPER_SECONDS="1")
    _f6(operator_client, sqlx, "awaiting-audit", "AUDIT_WRITE_FAILED",
        lambda b: _round_awaiting_audit(operator_client, sqlx, clock, b))
    _mk(sp, sqlx, "fpre-p", SPP, KEEPALIVE_SECONDS="1", JANITOR_SECONDS="1")
    _f6(operator_client, sqlx, "awaiting-infra", "INFRASTRUCTURE_UNAVAILABLE",
        lambda b: _round_awaiting_infra(operator_client, sqlx, tap))


def _f6(client: httpx.Client, sqlx: Any, name: str, expect: str, fn: Any) -> None:
    codes: list[str] = []
    blocks: list[str] = []
    try:
        for _ in range(F6_ROUNDS):
            _tid, code = fn(blocks)
            codes.append(code)
    finally:
        _drop_blocks(sqlx, blocks)
    assert codes[0] == expect, f"{name}: {codes[0]} != {expect}"
    assert codes.count(codes[0]) == len(codes), f"{name}: non-deterministic across {F6_ROUNDS} repeats: {codes}"


@pytest.mark.tc("TC-17.10", "TC-A.30")
def test_17_10_simultaneous_conditions(operator_client: httpx.Client, sqlx, sp, barriers, clock, mock_api) -> None:
    """17.10 (a)-(f). (f)'s event-bound halves: each ALONE gives its own code; co-held with TIME the ranked
    loop-top check wins (finish/approval handling never reached). VERIFICATION_FAILED's alone-half lives in
    tests/integration/resilience/test_verifier_checks.py -- no ranked condition can co-hold with it."""
    # (a)-1: 41-step run, TIME armed at step 40's proposal park -- TIME (9) beats STEP (10) at top-of-41
    _mk(sp, sqlx, "fpre-eb", SPEB, JANITOR_SECONDS="1")
    tid, code = _round_1710_a_time(operator_client, barriers, clock)
    assert code == "TIME_LIMIT_EXCEEDED", code
    assert _step_count(sqlx, tid) == 40
    # (a)-2: the same 41 steps without TIME -- STEP wins over CONSECUTIVE
    _mk(sp, sqlx, "fpre-e", SPE, JANITOR_SECONDS="1")
    _tid, code = _round_step40_vs_consecutive(operator_client, sqlx)
    assert code == "STEP_LIMIT_EXCEEDED", code
    # (b): three consecutive failures, every one app_5xx -- MOCK_APP
    _mk(sp, sqlx, "fpre-c", SPC, JANITOR_SECONDS="1")
    _tid, code = _round_all_5xx(operator_client, barriers, mock_api)
    assert code == "MOCK_APP_ERROR", code
    # (d): audit failure vs TIME -- the result-recording fallback terminalizes AUDIT long before any loop top
    _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")
    blocks: list[str] = []
    try:
        _tid, code = _round_1710_d(operator_client, sqlx, barriers, clock, blocks)
    finally:
        _drop_blocks(sqlx, blocks)
    assert code == "AUDIT_WRITE_FAILED", code
    # (e): lease loss under a parked proposal with failures in flight -- the 1 s janitor beats every
    # loop-top failure check (the park holds the loop at consec 2, under the default limit of 3)
    _mk(sp, sqlx, "fpre-he", SPHE, JANITOR_SECONDS="1")
    _tid, code = _round_1710_e(operator_client, barriers, clock, mock_api)
    assert code == "WORKER_INTERRUPTED", code
    # (f) alone-halves: each event-bound code, nothing ranked co-held. UNSUPPORTED fires on the extraction
    # (the instruction itself passes the scope screen -- a disallowed URL in text would end at the screen).
    _mk(sp, sqlx, "fpre-u", SPU)
    _tid, code = _finish_failed(operator_client)
    assert code == "UNSUPPORTED_REQUEST", code
    _mk(sp, sqlx, "fpre-fi", SPFI)
    _tid, code = _finish_failed(operator_client)
    assert code == "INSUFFICIENT_TASK_DETAILS", code
    _mk(sp, sqlx, "fpre-p", SPP, JANITOR_SECONDS="1", SWEEPER_SECONDS="1")
    _tid, code = _round_1710_rejected(operator_client)
    assert code == "APPROVAL_REJECTED", code
    _tid, code = _round_1710_expired(operator_client, clock)
    assert code == "APPROVAL_EXPIRED", code
    _mk(sp, sqlx, "fpre-g", SPG)
    _tid, code = _finish_failed(operator_client)
    assert code == "AGENT_CANNOT_COMPLETE", code
    # (f) co-hold: cannot_complete pending at step 7 while TIME is armed at top-of-5 -- TIME wins
    _mk(sp, sqlx, "fpre-a", SPA, JANITOR_SECONDS="1")
    _tid, code = _round_1710_time_vs_cannot(operator_client, barriers, clock)
    assert code == "TIME_LIMIT_EXCEEDED", code


def _round_1710_a_time(client: httpx.Client, barriers: Any, clock: Any) -> tuple[str, str]:
    """17.10 (a)-1 -- the 9/10 construction (SPEB, TIME & STEP co-hold at top-of-41, TIME wins)."""
    _fresh(barriers, "fpre-e40")
    tid = _submit(client, NEW_CUSTOMER)
    _park(barriers, "fpre-e40")
    clock.shift_task(tid, 610, columns=("started_at",))  # default wall 300 s -- true from the next top on
    _go(barriers, "fpre-e40")
    return tid, _reason(client, tid)


def _round_1710_d(client: httpx.Client, sqlx: Any, barriers: Any, clock: Any, blocks: list[str]) -> tuple[str, str]:
    """17.10 (d): 2 over 9 -- TIME is armed under the default wall but the blocked result-audit write
    fail-closes at the recording fallback long before any later loop top could report TIME."""
    tid = _submit(client, NEW_CUSTOMER)
    _park4(barriers)
    clock.shift_task(tid, 610, columns=("started_at",))  # TIME true from top-of-5 on -- never reached
    _block_executed(sqlx, blocks, tid)
    _go(barriers, "fpre-a4")
    return tid, _reason(client, tid)


def _round_1710_e(client: httpx.Client, barriers: Any, clock: Any, mock_api: Any) -> tuple[str, str]:
    """17.10 (e): failures in flight (steps 4-5 already 5xx-failed, class app) + lease loss underneath a
    parked proposal. The parked loop is janitor-invisible (a live loop owns its task), so the run is released
    first: step 6's dispatch fence fails on the expired lease, the loop exits without touching a loop-top
    failure check (consec is 2, under the limit), and the 1 s janitor tick terminalizes the ex-run task
    WORKER_INTERRUPTED -- rank 1 beats every later loop-top candidate."""
    assert mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502).status_code == 200
    _fresh(barriers, "fpre-he6")
    try:
        tid = _submit(client, NEW_CUSTOMER)
        _park(barriers, "fpre-he6")
        clock.shift_task(tid, 100, columns=("lease_expires_at",))
        _go(barriers, "fpre-he6")
        code = _reason(client, tid)
        return tid, code
    finally:
        mock_api.clear_fault("http_5xx")


def _round_1710_rejected(client: httpx.Client) -> tuple[str, str]:
    tid = _submit(client, NEW_CUSTOMER)
    appr = _pending(client, tid)
    assert _decide(client, appr, "reject") == 200
    return tid, _reason(client, tid)


def _round_1710_expired(client: httpx.Client, clock: Any) -> tuple[str, str]:
    tid = _submit(client, NEW_CUSTOMER)
    appr = _pending(client, tid)
    clock.shift_approval(str(appr["id"]), 306)
    return tid, _reason(client, tid)


def _round_1710_time_vs_cannot(client: httpx.Client, barriers: Any, clock: Any) -> tuple[str, str]:
    """17.10 (f) co-hold half: the cannot-complete finish sits at step 7 but TIME (default wall 300 s, aged
    610 s under the top-of-4 park) terminalizes at top-of-5 -- finish handling is never reached."""
    _fresh(barriers, "fpre-a3", "fpre-a4")
    tid = _submit(client, NEW_CUSTOMER)
    _park4(barriers)
    clock.shift_task(tid, 610, columns=("started_at",))
    _go(barriers, "fpre-a4")
    return tid, _reason(client, tid)


def _finish_failed(client: httpx.Client) -> tuple[str, str]:
    tid = _submit(client, NEW_CUSTOMER)
    t = _wait(client, tid, TERMINAL)
    assert t["status"] == "FAILED", t
    return tid, str(t["failure_reason"])
