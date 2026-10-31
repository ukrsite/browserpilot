# ruff: noqa: E501
"""Shared state-machine / failure-reason matrix drivers (TC-M.1..M.5, TC-25.16, TC-I.17).

Not a test module: ``tests/db/test_state_machine.py`` and ``tests/safety/test_si17_failure_reason_per_edge.py``
both call these drivers (the safety file adds the umbrella TC-I.17 over the same matrix).
"""

from __future__ import annotations

from tests.fixtures.plugins.db_roles import ALL_STATES, Scenario, Sqlx

LEGAL_EDGES = [
    ("PENDING", "RUNNING"),
    ("PENDING", "FAILED"),
    ("PENDING", "CANCELLED"),
    ("RUNNING", "AWAITING_APPROVAL"),
    ("RUNNING", "VERIFYING"),
    ("RUNNING", "FAILED"),
    ("RUNNING", "CANCELLED"),
    ("AWAITING_APPROVAL", "RUNNING"),
    ("AWAITING_APPROVAL", "FAILED"),
    ("AWAITING_APPROVAL", "CANCELLED"),
    ("VERIFYING", "SUCCEEDED"),
    ("VERIFYING", "FAILED"),
    ("VERIFYING", "CANCELLED"),
]
ILLEGAL_PAIRS = [(a, b) for a in ALL_STATES for b in ALL_STATES if a != b and (a, b) not in LEGAL_EDGES]
TERMINAL = ("SUCCEEDED", "FAILED", "CANCELLED")

ALL_CODES = [
    "HUMAN_INTERVENTION_REQUIRED", "APPROVAL_REJECTED", "APPROVAL_EXPIRED", "APPROVAL_PAYLOAD_MISMATCH",
    "VERIFICATION_FAILED", "WORKER_INTERRUPTED", "STEP_LIMIT_EXCEEDED", "TIME_LIMIT_EXCEEDED",
    "CONSECUTIVE_FAILURES_EXCEEDED", "AUDIT_WRITE_FAILED", "MODEL_PROVIDER_ERROR", "AMBIGUOUS_CUSTOMER",
    "PLAN_EXHAUSTED", "AGENT_CANNOT_COMPLETE", "UNSUPPORTED_REQUEST", "INSUFFICIENT_TASK_DETAILS",
    "LOGIN_FAILED", "MOCK_APP_ERROR", "INFRASTRUCTURE_UNAVAILABLE",
]
LEGAL_CODES = {
    "PENDING": {"INSUFFICIENT_TASK_DETAILS", "UNSUPPORTED_REQUEST", "MODEL_PROVIDER_ERROR", "INFRASTRUCTURE_UNAVAILABLE"},
    "RUNNING": set(ALL_CODES)
    - {"VERIFICATION_FAILED", "APPROVAL_REJECTED", "APPROVAL_EXPIRED", "UNSUPPORTED_REQUEST", "INSUFFICIENT_TASK_DETAILS"},
    "AWAITING_APPROVAL": {"APPROVAL_REJECTED", "APPROVAL_EXPIRED", "WORKER_INTERRUPTED", "AUDIT_WRITE_FAILED", "INFRASTRUCTURE_UNAVAILABLE"},
    "VERIFYING": {"VERIFICATION_FAILED"},
}
FAILED_EDGES = tuple(LEGAL_CODES)
REJECTED_STATES = {"23514", "42501"}  # check_violation (illegal edge/reason), insufficient_privilege (wrong role)


def _values(code: str | None) -> tuple[str, bool]:
    return code or "", code == "WORKER_INTERRUPTED"


def try_fail(x: Sqlx, role: str, task_id, code: str | None) -> str | None:
    """Direct UPDATE to FAILED with ``code`` as ``role``. WORKER_INTERRUPTED carries the review flag (CHECK)."""
    return x.sqlstate(
        role,
        "UPDATE tasks SET status = 'FAILED', failure_reason = $2::failure_reason, "
        "needs_operator_review = $3, needs_review_reason = CASE WHEN $3 THEN 'worker interrupted' END WHERE id = $1",
        task_id,
        code,
        code == "WORKER_INTERRUPTED",
    )


def _try_status(x: Sqlx, role: str, task_id, target: str) -> str | None:
    """UPDATE status to ``target`` as ``role``. bp_api holds UPDATE (status) only, so it sets nothing else."""
    if role == "bp_api":
        return x.sqlstate(role, "UPDATE tasks SET status = $2::task_status WHERE id = $1", task_id, target)
    return x.sqlstate(
        role,
        "UPDATE tasks SET status = $2::task_status, "
        "failure_reason = CASE WHEN $2 = 'FAILED' THEN 'PLAN_EXHAUSTED'::failure_reason END, "
        "finish_outcome = CASE WHEN $2 IN ('VERIFYING', 'SUCCEEDED') THEN 'completed' END WHERE id = $1",
        task_id,
        target,
    )


def expire_awaiting(x: Sqlx, t) -> bool:
    """Legitimate APPROVAL_EXPIRED: the sweeper function after the approval ran past expires_at."""
    x.run("bp_owner", "UPDATE approvals SET requested_at = requested_at - interval '3 hours', expires_at = expires_at - interval '3 hours' WHERE id = $1", t.approval)
    return bool(x.val("bp_orch", "SELECT approval_expire($1)", t.approval))


def run_m4(scn: Scenario, x: Sqlx) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """76 combos (+ the NULL-code attempts). Returns (accepted, rejected, problems)."""
    accepted: list[tuple[str, str]] = []
    rejected: list[tuple[str, str]] = []
    problems: list[str] = []
    for edge in FAILED_EDGES:
        probe = scn.task(state=edge)  # one task per edge serves every illegal attempt: a rejected UPDATE changes nothing
        for code in ALL_CODES:
            combo = (edge, code)
            if code in LEGAL_CODES[edge]:
                t = scn.task(state=edge)
                if edge == "VERIFYING":
                    ok = t.complete("fail")  # the only legitimate actor: verifier_complete
                    state = "FAILED" if ok else "?"
                elif edge == "AWAITING_APPROVAL" and code == "APPROVAL_REJECTED":
                    ok = t.decide("reject") == "rejected"
                    state = t.status
                elif edge == "AWAITING_APPROVAL" and code == "APPROVAL_EXPIRED":
                    ok = expire_awaiting(x, t)
                    state = t.status
                else:
                    ok = try_fail(x, "bp_orch", t.id, code) is None
                    state = t.status
                row = t.row()
                if ok and state == "FAILED" and str(row["failure_reason"]) == (
                    "VERIFICATION_FAILED" if edge == "VERIFYING" else code
                ):
                    accepted.append(combo)
                else:
                    problems.append(f"legal {combo} not accepted ({state}, {row['failure_reason']})")
            else:
                st = try_fail(x, "bp_orch", probe.id, code)
                if st in REJECTED_STATES and probe.status == edge and probe.row()["failure_reason"] is None:
                    rejected.append(combo)
                else:
                    problems.append(f"illegal {combo} not rejected (sqlstate {st}, status {probe.status})")
        st = try_fail(x, "bp_orch", probe.id, None)  # FAILED with a NULL code
        if st in REJECTED_STATES and probe.status == edge:
            rejected.append((edge, "<NULL>"))
        else:
            problems.append(f"FAILED with NULL code on {edge} not rejected ({st})")
    return accepted, rejected, problems


def run_m2(scn: Scenario, x: Sqlx) -> list[str]:
    """Every one of the 29 illegal ordered pairs, as bp_owner, bp_orch and bp_api."""
    problems: list[str] = []
    assert len(ILLEGAL_PAIRS) == 29
    probes = {s: scn.task(state=s) for s in ALL_STATES}
    for a, b in ILLEGAL_PAIRS:
        t = probes[a]
        for role in ("bp_owner", "bp_orch", "bp_api"):
            st = _try_status(x, role, t.id, b)
            msg = x.message(role)
            if st not in REJECTED_STATES:
                problems.append(f"{role}: {a}->{b} accepted (sqlstate {st})")
            elif a in TERMINAL and "immutable" not in msg:
                problems.append(f"{role}: {a}->{b} refused for another reason: {msg}")
            elif a not in TERMINAL and "illegal task transition" not in msg:
                problems.append(f"{role}: {a}->{b} refused for another reason: {msg}")
            if t.status != a:
                problems.append(f"{role}: {a}->{b} changed the row to {t.status}")
    return problems


def run_m3(scn: Scenario, x: Sqlx) -> list[str]:
    """From each terminal state: every other state is refused and the failure reason cannot change."""
    problems: list[str] = []
    for term in TERMINAL:
        t = scn.task(state=term)
        before = t.row()
        for other in ALL_STATES:
            if other == term:
                continue
            for role in ("bp_owner", "bp_orch", "bp_api"):
                st = _try_status(x, role, t.id, other)
                if st not in REJECTED_STATES:
                    problems.append(f"{role}: {term}->{other} accepted ({st})")
        for role in ("bp_owner", "bp_orch"):
            for code in ("PLAN_EXHAUSTED", "LOGIN_FAILED", None):
                st = x.sqlstate(role, "UPDATE tasks SET failure_reason = $2::failure_reason WHERE id = $1", t.id, code)
                if code == before["failure_reason"]:
                    continue  # writing the same value is not a change
                if st not in REJECTED_STATES:
                    problems.append(f"{role}: failure_reason {before['failure_reason']}->{code} on {term} accepted ({st})")
        after = t.row()
        if before["status"] != after["status"] or before["failure_reason"] != after["failure_reason"]:
            problems.append(f"terminal task {term} changed")
    return problems


def run_m5(scn: Scenario, x: Sqlx) -> list[str]:
    """Role-specific edges."""
    problems: list[str] = []

    def expect(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(msg)

    # bp_api only CANCELLED: every other legal target is refused for it, cancel works from each live state
    for src, dst, _code in (("PENDING", "RUNNING", None), ("PENDING", "FAILED", "UNSUPPORTED_REQUEST"), ("RUNNING", "VERIFYING", None),
                           ("RUNNING", "FAILED", "PLAN_EXHAUSTED"), ("AWAITING_APPROVAL", "RUNNING", None), ("AWAITING_APPROVAL", "FAILED", "WORKER_INTERRUPTED"),
                           ("VERIFYING", "SUCCEEDED", None), ("VERIFYING", "FAILED", "VERIFICATION_FAILED"), ("RUNNING", "AWAITING_APPROVAL", None)):
        t = scn.task(state=src)
        st = x.sqlstate(
            "bp_api",
            "UPDATE tasks SET status = $2::task_status WHERE id = $1",
            t.id, dst)
        expect(st in REJECTED_STATES and t.status == src, f"bp_api {src}->{dst} not refused ({st})")
    for src in ("PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING"):
        t = scn.task(state=src)
        expect(x.sqlstate("bp_api", "UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", t.id) is None and t.status == "CANCELLED", f"bp_api cancel from {src}")
    # bp_orch never CANCELLED
    for src in ("PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING"):
        t = scn.task(state=src)
        st = x.sqlstate("bp_orch", "UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", t.id)
        expect(st == "42501" and t.status == src, f"bp_orch cancel from {src} not refused ({st})")
    # AWAITING_APPROVAL -> RUNNING / FAILED(APPROVAL_*) directly: refused for every role, including a direct bp_owner session
    for role in ("bp_orch", "bp_api", "bp_owner"):
        t = scn.task(state="AWAITING_APPROVAL")
        st = x.sqlstate(role, "UPDATE tasks SET status = 'RUNNING' WHERE id = $1", t.id)
        expect(st in REJECTED_STATES and t.status == "AWAITING_APPROVAL", f"{role}: AWAITING->RUNNING direct not refused ({st})")
        for code in ("APPROVAL_REJECTED", "APPROVAL_EXPIRED"):
            st = x.sqlstate(role, "UPDATE tasks SET status = 'FAILED', failure_reason = $2::failure_reason WHERE id = $1", t.id, code)
            expect(st in REJECTED_STATES and t.status == "AWAITING_APPROVAL", f"{role}: AWAITING->FAILED({code}) direct not refused ({st})")
    # ... and the same edges succeed inside the definer functions
    t = scn.task(state="AWAITING_APPROVAL")
    expect(t.decide("approve") == "approved" and t.status == "RUNNING", "approval_decide approve edge")
    t = scn.task(state="AWAITING_APPROVAL")
    expect(t.decide("reject") == "rejected" and t.status == "FAILED" and t.row()["failure_reason"] == "APPROVAL_REJECTED", "approval_decide reject edge")
    # VERIFYING -> SUCCEEDED/FAILED only as bp_verify_definer (verifier_complete)
    for role in ("bp_owner", "bp_orch", "bp_api"):
        t = scn.task(state="VERIFYING")
        for tgt, code in (("SUCCEEDED", None), ("FAILED", "VERIFICATION_FAILED")):
            st = x.sqlstate(role, "UPDATE tasks SET status = $2::task_status, failure_reason = $3::failure_reason WHERE id = $1", t.id, tgt, code)
            expect(st in REJECTED_STATES and t.status == "VERIFYING", f"{role}: VERIFYING->{tgt} direct not refused ({st})")
    t = scn.task(state="VERIFYING")
    expect(t.complete("pass") and t.status == "SUCCEEDED", "verifier_complete pass edge")
    # AWAITING_APPROVAL -> FAILED(AUDIT_WRITE_FAILED / INFRASTRUCTURE_UNAVAILABLE): bp_orch (and bp_owner) allowed, bp_api refused
    for code in ("AUDIT_WRITE_FAILED", "INFRASTRUCTURE_UNAVAILABLE"):
        t = scn.task(state="AWAITING_APPROVAL")
        expect(x.sqlstate("bp_api", "UPDATE tasks SET status = 'FAILED', failure_reason = $2::failure_reason WHERE id = $1", t.id, code) in REJECTED_STATES and t.status == "AWAITING_APPROVAL", f"bp_api {code} not refused")
        expect(try_fail(x, "bp_orch", t.id, code) is None and t.status == "FAILED", f"bp_orch {code} refused")
        t = scn.task(state="AWAITING_APPROVAL")
        expect(try_fail(x, "bp_owner", t.id, code) is None and t.status == "FAILED", f"bp_owner {code} refused")
    return problems
