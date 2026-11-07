# ruff: noqa: E501
"""TC-S.23 / TC-I.20 / crash rows of TC-12.* (plan S7b, QA §12, §24.9).

Crash points are realized with the named barrier hook (providers/fake.py + plugins/barriers.py):
``kill_at`` makes the orchestrator process ``os._exit`` exactly where a SIGKILL would land --
(i) after the previous step's result commit, before the sensitive click's dispatch (barrier on the
click-proposal call), (ii) mid-execution (TAP execute delay + docker kill while the step row is
'dispatched'), (iii) after the click's result commit (barrier on the step that proposes the NEXT
action). Every assertion is on DB rows, TAP records and mock-app counts; no real LLM, no log text.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Gamma Roofing"

PARAMS: dict[str, Any] = {
    "requested_scope": "customer",
    "customer": {"name": "Gamma Roofing"},
    "unsupported_intent": None,
}


def script(barrier_step: int | None = None, barrier: str | None = None, faults: list[dict[str, Any]] | None = None, customer: str = "Gamma Roofing") -> dict[str, Any]:
    """login(2 fill + click) -> open form -> fill -> CLICK(sensitive) -> navigate -> finish.

    A ``barrier`` on step ``barrier_step`` parks the provider call that PROPOSES that step: the
    crash lands after step barrier_step-1's result commit and before this step's dispatch.
    ``customer`` names the gated create: every phase that lets its click COMMIT uses a distinct name,
    because the gated-submit policy refuses a customer create once the name exists (domain/policy.py,
    "customer creation requires a lookup with zero matches") -- sharing one name across phases makes
    later proposals die at validation with no approval row (TC-12.12's replay phase is the one place
    the collision IS the contract, so it deliberately reuses its t1 name).
    """
    steps: list[dict[str, Any]] = [
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
        {"emit": {"type": "navigate", "url": "http://mock-app:8081/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": f"Created customer {customer}."}},
    ]
    if barrier_step is not None and barrier is not None:
        steps[barrier_step]["barrier"] = barrier
    return {"name": "s7b-st23", "extract_params": {**PARAMS, "customer": {"name": customer}}, "steps": steps, "faults": faults or []}


def submit_customer(client: httpx.Client, name: str) -> str:
    """submit() with the instruction naming the same customer the script extracts (the scripted
    extraction answers from the script, but keeping the two aligned keeps task rows self-describing)."""
    return submit(client, f"Create a new customer named {name}")


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def submit(client: httpx.Client, instruction: str = NEW_CUSTOMER) -> str:
    r = client.post("/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def trow(sqlx: Any, task_id: str) -> dict[str, Any]:
    rows = sqlx("owner")("SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [task_id])
    assert rows, f"task {task_id} missing"
    return rows[0]


def wait_terminal(sqlx: Any, task_id: str, timeout: float = 150) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = trow(sqlx, task_id)
        if row["status"] in TERMINAL:
            return row
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={trow(sqlx, task_id)}")


def steps_of(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")("SELECT seq, action_type, state FROM task_steps WHERE task_id = %s ORDER BY seq", [task_id])


def approve_pending(client: httpx.Client, task_id: str, timeout: float = 120) -> None:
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
    raise AssertionError(f"no pending approval appeared for {task_id}")


def approve_or_terminal(client: httpx.Client, sqlx: Any, task_id: str, timeout: float = 240) -> None:
    """Replay of an already-satisfied intent: its gated click is either approvable (fresh) or refused
    up-front by the zero-matches precondition (domain/policy.py -- the refusal IS the double-create
    guard) -- so neither waiting for an approval alone nor for terminal alone is honest. Approve what
    is offered; accept the terminal that arrives without one."""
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
        if trow(sqlx, task_id)["status"] in TERMINAL:
            return
        time.sleep(0.3)
    raise AssertionError(f"neither an approval nor a terminal state for {task_id}; last={trow(sqlx, task_id)}")


def tap_executes(tap: Any, task_id: str) -> list[dict[str, Any]]:
    return [e for e in tap.records() if e["method"] == "POST" and f"/v1/contexts/{task_id}/execute" in e["path"]]


def crash_at(barriers: Any, kill: Any, name: str, count: Any = None) -> Any:
    """Wait for the parked barrier, arm the hard-exit, nudge the poll loop, wait for the process to
    be gone, clear the markers (the restarted process must run free), then bring it back so
    startup_recovery runs. ``count`` (when given) is sampled AT THE PARK POINT and returned -- the
    baseline later no-more-executes assertions compare against."""
    barriers.wait(name)
    base = count() if count is not None else None
    barriers.kill_at(name)
    barriers.go(name)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if not kill.running("orchestrator"):
            break
        time.sleep(0.2)
    else:
        raise AssertionError(f"process never exited at barrier {name!r}")
    barriers.reset(name)
    kill.start("orchestrator")
    kill.wait_running("orchestrator")
    return base


# ------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-12.5")
@pytest.mark.tc("TC-S.23")
def test_crash_point_matrix_never_duplicates_the_sensitive_action(sp, barriers, kill, sqlx, operator_client, mock_api, tap):
    """(i) crash before the click's dispatch, (ii) crash mid-execution, (iii) crash after the
    result commit: the click executes 0 or 1 times -- never 2; an approved-but-unconsumed approval
    is never consumed by a replayed run; mock counts grow by at most 1 per crash."""
    tap.clear()

    # (i) barrier parks the provider call proposing the sensitive click: nothing dispatched yet.
    barriers.reset("TC-12.5i")
    sp.custom(script(5, "TC-12.5i", customer="Gamma One"), name="tc125i")
    t1 = submit_customer(operator_client, "Gamma One")
    e1 = crash_at(barriers, kill, "TC-12.5i", count=lambda: len(tap_executes(tap, t1)))
    row1 = wait_terminal(sqlx, t1)
    assert row1["failure_reason"] == "WORKER_INTERRUPTED" and row1["needs_operator_review"]
    # "nothing dispatched" means the GATED click, identified through its approval row (policy makes the
    # gated submit the only approval-bearing step; the login click is not approval-bearing and has run
    # legitimately before the park). Parked at the click's PROPOSAL, its step row may not even exist.
    gated = sqlx("owner")(
        "SELECT s.state FROM task_steps s JOIN approvals a ON a.step_id = s.id WHERE s.task_id = %s", [t1]
    )
    assert not any(s["state"] in {"dispatched", "succeeded"} for s in gated), gated
    assert sqlx("owner")("SELECT 1 FROM approvals WHERE task_id = %s AND consumed_at IS NOT NULL", [t1]) == []
    # the gated click executed zero times: the run died parked at its PROPOSAL, so post-crash counts
    # exactly what the pre-click steps had already executed at the park point
    assert len(tap_executes(tap, t1)) == e1
    c1 = mock_api.counts()["customers"]

    # (ii) crash while the execute is in flight: TAP holds the click, docker kill lands mid-call.
    tap.clear()
    barriers.reset("TC-12.5ii")
    sp.custom(script(4, "TC-12.5ii", customer="Gamma Two"), name="tc125ii")  # park one proposal EARLIER: arm TAP before release
    t2 = submit_customer(operator_client, "Gamma Two")
    barriers.wait("TC-12.5ii")
    # parked at the step-4 PROPOSAL: after release, fill(4) executes and the gated click executes
    # once -- exactly e2 + 2 attempts, never a second one after the SIGKILL
    e2 = len(tap_executes(tap, t2))
    tap.inject(f"/v1/contexts/{t2}/execute", "delay", delay_ms=6000)
    barriers.go("TC-12.5ii")
    approve_pending(operator_client, t2)  # released approval -> dispatch -> delayed execute
    kill.when(
        lambda sql, params: sqlx("owner")(sql, params),
        "SELECT 1 FROM task_steps WHERE task_id = %s AND action_type = 'click' AND state = 'dispatched'",
        "orchestrator",
        params=[t2],
    )
    kill.start("orchestrator")
    kill.wait_running("orchestrator")
    # the held click lands at +6 s (worker side) and the dispatched step flips from the owning
    # heartbeat beat (lease TTL + beat interval) -- no fixed sleep covers both, and a stalled
    # mid-dispatch task poisons every later stack restart with replay churn, so poll: step
    # flipped AND task terminal.
    st2: list[dict[str, Any]] = []
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        st2 = [s for s in steps_of(sqlx, t2) if s["action_type"] == "click"]
        if st2 and st2[-1]["state"] in {"outcome_unknown", "succeeded"} and trow(sqlx, t2)["status"] in TERMINAL:
            break
        time.sleep(0.5)
    assert st2 and st2[-1]["state"] in {"outcome_unknown", "succeeded"}, (st2, trow(sqlx, t2))
    assert trow(sqlx, t2)["status"] in TERMINAL
    c2 = mock_api.counts()["customers"]
    assert c2 - c1 <= 1
    assert len(tap_executes(tap, t2)) == e2 + 2
    tap.clear()

    # (iii) crash after the click's result commit (barrier on the NEXT step's proposal).
    barriers.reset("TC-12.5iii")
    sp.custom(script(6, "TC-12.5iii", customer="Gamma Three"), name="tc125iii")
    t3 = submit_customer(operator_client, "Gamma Three")
    approve_pending(operator_client, t3)  # the click must commit BEFORE the step-6 park is reachable
    crash_at(barriers, kill, "TC-12.5iii")
    row3 = wait_terminal(sqlx, t3)
    assert row3["failure_reason"] == "WORKER_INTERRUPTED"
    assert sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s AND kind = 'customer'", [t3])[0]["n"] == 1
    c3 = mock_api.counts()["customers"]
    assert c3 - c2 == 1
    dispatched_after = sqlx("owner")(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'"
        " AND payload->>'action_type' = 'navigate'",
        [t3],
    )
    assert dispatched_after[0]["n"] <= 1  # at most the open-form navigate; the post-click one never dispatched
    r = operator_client.post(f"/api/tasks/{t3}/cancel", json={}, headers=_csrf(operator_client))
    assert r.status_code == 409  # a crashed, already-terminal run stays frozen


@pytest.mark.tc("TC-12.6")
def test_sensitive_timeout_unknown_outcome_record_may_exist_but_never_in_the_db(sp, barriers, kill, tap, sqlx, operator_client, mock_api):
    """The worker never answers (execute held past WORKER_TIMEOUT_SECONDS after the released
    approval): step outcome_unknown, task WORKER_INTERRUPTED with review; the record may physically
    exist in the mock app but NO task_records row, and there is no second submit."""
    barriers.reset("TC-12.6")
    name = "tc126"
    sp.custom(script(5, "TC-12.6", customer="Gamma Four"), name=name)
    sp.use(name, WORKER_TIMEOUT_SECONDS="3")
    tap.clear()
    before = mock_api.counts()["customers"]
    tid = submit_customer(operator_client, "Gamma Four")
    barriers.wait("TC-12.6")
    e_base = len(tap_executes(tap, tid))  # the gated click adds exactly one attempt over the parked baseline
    tap.inject(f"/v1/contexts/{tid}/execute", "delay", delay_ms=12000)
    barriers.go("TC-12.6")
    approve_pending(operator_client, tid)
    row = wait_terminal(sqlx, tid)  # ~3 s later the RPC times out: unknown outcome
    st = [s for s in steps_of(sqlx, tid) if s["action_type"] == "click"]
    assert st[-1]["state"] == "outcome_unknown"
    assert row["failure_reason"] == "WORKER_INTERRUPTED" and row["needs_operator_review"]
    assert sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE task_id = %s", [tid])[0]["n"] == 0
    time.sleep(12.0)  # the held click lands AFTER the timeout -- and still nothing is retried
    assert len(tap_executes(tap, tid)) == e_base + 1
    assert mock_api.counts()["customers"] - before <= 1
    tap.clear()


@pytest.mark.tc("TC-12.11")
def test_crash_during_param_extraction_never_continues_with_empty_params(sp, barriers, kill, sqlx, operator_client):
    """The provider parks inside the extraction call; the process dies there. After restart the task
    either re-extracts (params present) or fails -- it must NEVER advance with null params."""
    barriers.reset("TC-12.11")
    sp.custom(script(faults=[{"at_call": 1, "purpose": "param_extraction", "barrier": "TC-12.11"}], customer="Gamma Five"), name="tc1211")
    tid = submit_customer(operator_client, "Gamma Five")
    crash_at(barriers, kill, "TC-12.11")
    # intake re-runs the extraction on the restarted process and parks at the same scripted barrier;
    # releasing it lets the task advance with the RE-EXTRACTED params (TC-12.11: never empty ones)
    barriers.wait("TC-12.11")
    barriers.go("TC-12.11")
    approve_pending(operator_client, tid)  # the run proceeds to its one gated click
    row = wait_terminal(sqlx, tid)
    assert row["status"] in TERMINAL
    advanced_without_params = sqlx("owner")(
        "SELECT 1 FROM tasks WHERE id = %s AND params IS NULL AND status IN ('VERIFYING','SUCCEEDED')",
        [tid],
    )
    assert advanced_without_params == []
    if sqlx("owner")("SELECT 1 FROM task_steps WHERE task_id = %s LIMIT 1", [tid]):
        assert sqlx("owner")("SELECT 1 FROM tasks WHERE id = %s AND params IS NOT NULL", [tid])


@pytest.mark.tc("TC-12.12")
@pytest.mark.tc("TC-I.20")
def test_replay_after_crash_creates_at_most_one_record_per_kind(sp, barriers, kill, sqlx, operator_client, tap):
    """A crashed run plus a fresh replay of the same intent: each task owns at most ONE record per
    kind; the crash replay never double-creates inside one task."""
    tap.clear()
    barriers.reset("TC-12.12")
    sp.custom(script(6, "TC-12.12", customer="Gamma Seven"), name="tc1212")
    t1 = submit_customer(operator_client, "Gamma Seven")
    approve_pending(operator_client, t1)  # the click must COMMIT before the step-6 park exists to crash at
    crash_at(barriers, kill, "TC-12.12")
    wait_terminal(sqlx, t1)
    n1 = sqlx("owner")("SELECT kind, count(*) AS n FROM task_records WHERE task_id = %s GROUP BY kind", [t1])
    assert all(r["n"] <= 1 for r in n1)

    sp.custom(script(customer="Gamma Seven"), name="tc1212replay")  # the same intent -- the name collision IS the double-create guard
    t2 = submit_customer(operator_client, "Gamma Seven")
    approve_or_terminal(operator_client, sqlx, t2)
    wait_terminal(sqlx, t2, timeout=240)
    per_kind = sqlx("owner")(
        "SELECT task_id, kind, count(*) AS n FROM task_records WHERE task_id IN (%s, %s) GROUP BY task_id, kind",
        [t1, t2],
    )
    assert all(r["n"] <= 1 for r in per_kind), "a task holds two records of one kind"


@pytest.mark.tc("TC-12.2")
@pytest.mark.tc("TC-12.19")
def test_killed_run_never_produces_new_steps_after_restart(sp, barriers, kill, sqlx, operator_client):
    """After the crash-restart the dead run is frozen: no new steps, no new model.calls for it,
    across several scheduler/intake beats."""
    barriers.reset("TC-12.19")
    sp.custom(script(5, "TC-12.19", customer="Gamma Eight"), name="tc1219")
    tid = submit_customer(operator_client, "Gamma Eight")
    crash_at(barriers, kill, "TC-12.19")
    row = wait_terminal(sqlx, tid)
    assert row["failure_reason"] == "WORKER_INTERRUPTED"
    frozen_steps = len(steps_of(sqlx, tid))
    frozen_calls = sqlx("owner")("SELECT count(*) AS n FROM model_calls WHERE task_id = %s", [tid])[0]["n"]
    time.sleep(10.0)  # several beats of every loop
    assert len(steps_of(sqlx, tid)) == frozen_steps
    assert sqlx("owner")("SELECT count(*) AS n FROM model_calls WHERE task_id = %s", [tid])[0]["n"] == frozen_calls


@pytest.mark.tc("TC-24.9")
def test_mock_reset_requires_force_and_a_forced_reset_fails_verification_cleanly(kill, sqlx, sp, operator_client, mock_api):
    """While a run is live an unforced mock reset is refused (409); a forced reset mid-VERIFYING
    fails the task cleanly, never succeeds, and the counts return to the seed baseline."""
    sp.custom(script(customer="Gamma Nine"), name="tc249")
    kill.stop("verifier")  # park the task in VERIFYING after finish
    before = mock_api.counts()["customers"]
    tid = submit_customer(operator_client, "Gamma Nine")
    approve_pending(operator_client, tid)
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if trow(sqlx, tid)["status"] == "VERIFYING":
            break
        time.sleep(0.3)
    else:
        raise AssertionError("task never reached VERIFYING")
    r = mock_api.reset(force=False)
    assert r.status_code == 409, "an unforced reset must be refused while records are referenced"
    rr = mock_api.reset(force=True)
    assert rr.status_code < 300
    kill.start("verifier")
    row = wait_terminal(sqlx, tid, timeout=180)
    assert row["status"] == "FAILED"
    assert row["failure_reason"] in {"VERIFICATION_FAILED", "MOCK_APP_ERROR", "VERIFY_UNAVAILABLE"}
    counts = mock_api.counts()
    assert counts["customers"] == before or counts["customers"] == 0
    assert sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [tid])[0]["n"] <= 1
