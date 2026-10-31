# ruff: noqa: E501
"""tasks guards: insert guard, terminal immutability, set-once params, record freeze, CHECKs, api limits, forged success.

TC-2.23, TC-D.4, TC-25.4   tasks_insert_guard per guarded column, as bp_api / bp_orch / bp_owner
TC-D.10                    tasks_guard terminal immutability
TC-D.11                    params set-once, verifying_started_at, created_records freeze, tasks_no_delete
TC-25.14                   bp_api column limits
TC-25.6, TC-7.12           nobody forges SUCCEEDED
TC-25.7                    CHECK violations and boundary values
TC-17.15                   tasks_verify_needs_completed
TC-15.11                   one active task per profile
TC-D.13                    unique indexes
"""

from __future__ import annotations

import json

import pytest

from tests.fixtures.plugins.db_roles import LIMITS, SCOPE_CUSTOMER

pytestmark = pytest.mark.db

# one INSERT variant per guarded column (value expressions are SQL literals)
INSERT_VARIANTS = {
    "status=RUNNING": ("status", "'RUNNING'"),
    "status=SUCCEEDED": ("status", "'SUCCEEDED'"),
    "status=FAILED": ("status", "'FAILED'"),
    "params": ("params", "'" + json.dumps(SCOPE_CUSTOMER) + "'::jsonb"),
    "params_schema_version": ("params_schema_version", "'1'"),
    "failure_reason": ("failure_reason", "'PLAN_EXHAUSTED'"),
    "failure_detail": ("failure_detail", "'x'"),
    "finish_outcome": ("finish_outcome", "'completed'"),
    "summary_display": ("summary_display", "'x'"),
    "started_at": ("started_at", "now()"),
    "finished_at": ("finished_at", "now()"),
    "created_records": ("created_records", "'[{\"kind\":\"customer\"}]'::jsonb"),
    "plan_state": ("plan_state", "'{\"a\":1}'::jsonb"),
    "metrics": ("metrics", "'{\"a\":1}'::jsonb"),
    "step_count": ("step_count", "1"),
    "consecutive_failures": ("consecutive_failures", "1"),
    "approval_wait_seconds": ("approval_wait_seconds", "1"),
    "needs_operator_review": ("needs_operator_review", "true"),
    "needs_review_reason": ("needs_review_reason", "'x'"),
    "relogin_used": ("relogin_used", "true"),
    "lease_owner": ("lease_owner", "'o'"),
    "lease_expires_at": ("lease_expires_at", "now()"),
    "verify_lease_owner": ("verify_lease_owner", "'o'"),
    "verify_lease_expires_at": ("verify_lease_expires_at", "now()"),
    "intake_lease_owner": ("intake_lease_owner", "'o'"),
    "intake_lease_expires_at": ("intake_lease_expires_at", "now()"),
    "intake_attempts": ("intake_attempts", "1"),
    "intake_last_error": ("intake_last_error", "'provider'"),
    "verifying_started_at": ("verifying_started_at", "now()"),
    "verification_overdue_at": ("verification_overdue_at", "now()"),
}


def _insert_variant(x, role, scn, col, expr):
    return x.sqlstate(
        role,
        f"INSERT INTO tasks (instruction, target_profile, limits, created_by, {col}) "
        f"VALUES ('create customer', $1, $2::jsonb, $3, {expr})",
        scn.profile(),
        LIMITS,
        scn.operator.id,
    )


def _insert_insert_guard(scn, x):
    problems = []
    for role in ("bp_api", "bp_orch", "bp_owner"):
        for name, (col, expr) in INSERT_VARIANTS.items():
            st = _insert_variant(x, role, scn, col, expr)
            msg = x.message(role)
            if role == "bp_orch":
                if st != "42501":  # bp_orch holds no INSERT privilege on tasks at all
                    problems.append(f"bp_orch {name}: {st}")
            elif st != "23514" or "fresh PENDING" not in msg:
                problems.append(f"{role} {name}: sqlstate {st}, {msg[:80]}")
        # positive control: a plain PENDING insert passes for the roles that may insert
        if role != "bp_orch":
            st = x.sqlstate(role, "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('ok', $1, $2::jsonb, $3)", scn.profile(), LIMITS, scn.operator.id)
            if st is not None:
                problems.append(f"{role} plain PENDING insert refused: {st} {x.message(role)}")
    assert x.sqlstate("bp_orch", "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('ok', $1, $2::jsonb, $3)", scn.profile(), LIMITS, scn.operator.id) == "42501"
    return problems


@pytest.mark.tc("TC-2.23")
def test_insert_guard_rejects_each_non_initial_value(scn, SQLX):
    assert _insert_insert_guard(scn, SQLX) == []


@pytest.mark.tc("TC-D.4")
def test_insert_guard_one_violation_per_guarded_column(scn, SQLX):
    assert len(INSERT_VARIANTS) >= 24
    assert _insert_insert_guard(scn, SQLX) == []


@pytest.mark.tc("TC-25.4")
def test_insert_guard_all_roles(scn, SQLX):
    # restated for the umbrella: SUCCEEDED/RUNNING status, params, reason, outcome, finished_at, records, counters, leases, review flag
    for name in ("status=SUCCEEDED", "status=RUNNING", "params", "failure_reason", "finish_outcome", "finished_at",
                 "created_records", "step_count", "consecutive_failures", "lease_owner", "needs_operator_review"):
        col, expr = INSERT_VARIANTS[name]
        assert _insert_variant(SQLX, "bp_api", scn, col, expr) == "23514", name
        assert _insert_variant(SQLX, "bp_owner", scn, col, expr) == "23514", name
        assert _insert_variant(SQLX, "bp_orch", scn, col, expr) == "42501", name


@pytest.mark.tc("TC-D.10")
def test_terminal_immutability(scn, SQLX):
    x = SQLX
    for term in ("SUCCEEDED", "FAILED", "CANCELLED"):
        t = scn.task(state=term)
        other_profile = scn.profile()
        frozen = {
            "failure_reason": "failure_reason = 'LOGIN_FAILED'" if term != "FAILED" else "failure_reason = 'LOGIN_FAILED'",
            "params": "params = '{\"scope\":\"customer\",\"customer\":{\"name\":\"X\"}}'::jsonb",
            "instruction": "instruction = 'changed'",
            "created_by": f"created_by = '{scn.user('auditor').id}'",
            "target_profile": f"target_profile = '{other_profile}'",
            "idempotency_key": "idempotency_key = 'k', idempotency_request_hash = repeat('a', 64)",
            "finished_at": "finished_at = now() + interval '1 day'",
            "status": "status = 'RUNNING'",
        }
        for name, assignment in frozen.items():
            if term == "CANCELLED" and name == "params":
                continue  # a cancelled task may have NULL params: setting them is the 'set once' path, covered below
            st = x.sqlstate("bp_owner", f"UPDATE tasks SET {assignment} WHERE id = $1", t.id)
            assert st in ("23514", "42501"), (term, name, st)
            assert t.row()["instruction"] == "create customer Beta Heating"
        # bp_orch (column grants): failure_reason/params/status are within its grants and still frozen
        for assignment in ("failure_reason = 'LOGIN_FAILED'", "status = 'RUNNING'", "params = '{\"scope\":\"job\",\"customer\":{},\"job\":{}}'::jsonb"):
            st = x.sqlstate("bp_orch", f"UPDATE tasks SET {assignment} WHERE id = $1", t.id)
            assert st in ("23514", "42501"), (term, assignment, st)
        # allowed on a terminal row: needs_operator_review (+reason), metrics, step results
        assert x.sqlstate("bp_orch", "UPDATE tasks SET needs_operator_review = true, needs_review_reason = 'late' WHERE id = $1", t.id) is None
        assert x.sqlstate("bp_orch", "UPDATE tasks SET metrics = metrics || '{\"k\":1}'::jsonb WHERE id = $1", t.id) is None
        if t.step_ids:
            assert x.sqlstate("bp_orch", "UPDATE task_steps SET execution_result = '{}'::jsonb WHERE id = $1", t.step_ids[0]) is None
        row = t.row()
        assert row["needs_operator_review"] is True and row["metrics"]["k"] == 1
    # created_records: allowed on a terminal task until verifying started, frozen afterwards
    t = scn.task(state="FAILED")
    assert t.row()["verifying_started_at"] is None
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[{\"kind\":\"customer\",\"id\":\"1\"}]'::jsonb WHERE id = $1", t.id) is None
    t = scn.task(state="SUCCEEDED")
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[{\"kind\":\"customer\"}]'::jsonb WHERE id = $1", t.id) == "23514"


@pytest.mark.tc("TC-D.11")
def test_params_set_once_freeze_and_no_delete(scn, SQLX):
    x = SQLX
    t = scn.task()
    # params: first write ok, identical rewrite ok, different rewrite rejected
    t.set_params()
    assert x.sqlstate("bp_orch", "UPDATE tasks SET params = $2::jsonb WHERE id = $1", t.id, SCOPE_CUSTOMER) is None
    other = {**SCOPE_CUSTOMER, "customer": {"name": "Other"}}
    assert x.sqlstate("bp_orch", "UPDATE tasks SET params = $2::jsonb WHERE id = $1", t.id, other) == "23514"
    assert x.sqlstate("bp_owner", "UPDATE tasks SET params = $2::jsonb WHERE id = $1", t.id, other) == "23514"
    # verifying_started_at is set only by RUNNING -> VERIFYING
    r = scn.task(state="RUNNING")
    assert x.sqlstate("bp_owner", "UPDATE tasks SET verifying_started_at = now() WHERE id = $1", r.id) == "23514"
    assert x.sqlstate("bp_orch", "UPDATE tasks SET verifying_started_at = now() WHERE id = $1", r.id) == "42501"
    v = scn.task(state="VERIFYING")
    assert x.sqlstate("bp_owner", "UPDATE tasks SET verifying_started_at = now() + interval '1 hour' WHERE id = $1", v.id) == "23514"
    # created_records frozen from verification start (also for VERIFYING -> CANCELLED)
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[{\"kind\":\"customer\"}]'::jsonb WHERE id = $1", v.id) == "23514"
    v.to_cancelled()
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[{\"kind\":\"customer\"}]'::jsonb WHERE id = $1", v.id) == "23514"
    # tasks are never deleted
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert x.sqlstate(role, "DELETE FROM tasks WHERE id = $1", t.id) == "42501"
        assert x.sqlstate(role, "TRUNCATE tasks") == "42501"
    assert x.sqlstate("bp_owner", "DELETE FROM tasks WHERE id = $1", t.id) == "42501"
    assert x.sqlstate("bp_owner", "TRUNCATE tasks CASCADE") == "42501"
    assert x.val("bp_owner", "SELECT count(*) FROM tasks WHERE id = $1", t.id) == 1


@pytest.mark.tc("TC-25.14")
def test_api_cannot_touch_leases_or_plan_state_but_can_cancel(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    for assignment in ("lease_owner = 'evil'", "lease_expires_at = now() + interval '1 day'", "plan_state = '{\"x\":1}'::jsonb"):
        assert x.sqlstate("bp_api", f"UPDATE tasks SET {assignment} WHERE id = $1", t.id) == "42501", assignment
    for target in ("VERIFYING", "FAILED", "AWAITING_APPROVAL", "PENDING", "SUCCEEDED"):
        st = x.sqlstate("bp_api", "UPDATE tasks SET status = $2::task_status WHERE id = $1", t.id, target)
        assert st in ("23514", "42501") and t.status == "RUNNING", target
    assert x.sqlstate("bp_api", "UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", t.id) is None
    assert t.status == "CANCELLED"


@pytest.mark.tc("TC-25.6")
def test_nobody_can_forge_success_on_a_verifying_task(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    for role in ("bp_api", "bp_orch", "bp_owner"):
        st = x.sqlstate(role, "UPDATE tasks SET status = 'SUCCEEDED' WHERE id = $1", t.id)
        assert st in ("42501", "23514"), (role, st)
        assert t.status == "VERIFYING"
    assert t.complete("pass") and t.status == "SUCCEEDED"  # only verifier_complete can


@pytest.mark.tc("TC-7.12")
def test_success_cannot_be_forged_by_insert_update_or_report(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    for role in ("bp_api", "bp_orch", "bp_owner", "bp_verifier"):
        # INSERT of a SUCCEEDED task
        st = x.sqlstate(role, "INSERT INTO tasks (instruction, target_profile, limits, created_by, status, finish_outcome, verifying_started_at, finished_at) "
                        "VALUES ('x', $1, $2::jsonb, $3, 'SUCCEEDED', 'completed', now(), now())", scn.profile(), LIMITS, scn.operator.id)
        assert st in ("23514", "42501"), (role, st)
        st = x.sqlstate(role, "UPDATE tasks SET status = 'SUCCEEDED' WHERE id = $1", t.id)
        assert st in ("23514", "42501"), (role, st)
        st = x.sqlstate(role, "INSERT INTO verification_reports (task_id, scope, overall, checks, verifier_identity, started_at) "
                        "VALUES ($1, 'customer', 'pass', $2::jsonb, 'forged', now())", t.id, [{"record": "customer", "check": "exists_unique", "status": "pass"}])
        assert st in ("42501", "23514"), (role, st)  # grants or the insert guard
    assert t.status == "VERIFYING"
    assert x.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id) == 0


@pytest.mark.tc("TC-25.7")
def test_check_violations_and_boundaries(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    # --- limits shape and range (insert as bp_owner so only the CHECK speaks)
    def ins(limits, role="bp_owner"):
        return x.sqlstate(role, "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('x', $1, $2::jsonb, $3)", scn.profile(), limits, scn.operator.id)

    bad_limits = [
        {}, {**LIMITS, "extra": 1}, {k: v for k, v in LIMITS.items() if k != "max_steps"}, [1],
        {**LIMITS, "max_steps": 0}, {**LIMITS, "max_steps": 101},
        {**LIMITS, "max_wall_clock_seconds": 29}, {**LIMITS, "max_wall_clock_seconds": 3601},
        {**LIMITS, "max_consecutive_failures": 0}, {**LIMITS, "max_consecutive_failures": 11},
        {**LIMITS, "approval_timeout_seconds": 59}, {**LIMITS, "approval_timeout_seconds": 86401},
    ]
    for lim in bad_limits:
        assert ins(lim) == "23514", lim
    good_limits = [
        {"max_steps": 1, "max_wall_clock_seconds": 30, "max_consecutive_failures": 1, "approval_timeout_seconds": 60},
        {"max_steps": 100, "max_wall_clock_seconds": 3600, "max_consecutive_failures": 10, "approval_timeout_seconds": 86400},
    ]
    for lim in good_limits:
        assert ins(lim) is None, lim
    # --- params.scope shape (bp_orch sets params on PENDING tasks)
    for params in ({"scope": ["customer"], "customer": {}}, {"scope": "all", "customer": {}}, {"customer": {}},
                   {"scope": "customer"}, {"scope": "job", "customer": {}}, {"scope": "invoice", "customer": {}, "job": {}}):
        p = scn.task()
        assert x.sqlstate("bp_orch", "UPDATE tasks SET params = $2::jsonb WHERE id = $1", p.id, params) == "23514", params
    for params in ({"scope": "customer", "customer": {}}, {"scope": "job", "customer": {}, "job": {}},
                   {"scope": "invoice", "customer": {}, "job": {}, "invoice": {}}):
        p = scn.task()
        assert x.sqlstate("bp_orch", "UPDATE tasks SET params = $2::jsonb WHERE id = $1", p.id, params) is None, params
    # --- VERIFYING/SUCCEEDED need finish_outcome completed
    r = scn.task(state="RUNNING")
    for outcome in (None, "cannot_complete"):
        assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'VERIFYING', finish_outcome = $2 WHERE id = $1", r.id, outcome) == "23514"
    # --- WORKER_INTERRUPTED implies needs_operator_review
    assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'FAILED', failure_reason = 'WORKER_INTERRUPTED' WHERE id = $1", t.id) == "23514"
    assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'FAILED', failure_reason = 'WORKER_INTERRUPTED', needs_operator_review = true WHERE id = $1", t.id) is None
    # --- FAILED without a code, a code without FAILED
    f = scn.task(state="RUNNING")
    assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'FAILED' WHERE id = $1", f.id) == "23514"
    assert x.sqlstate("bp_orch", "UPDATE tasks SET failure_reason = 'PLAN_EXHAUSTED' WHERE id = $1", f.id) == "23514"


@pytest.mark.tc("TC-17.15")
def test_verify_states_need_completed_outcome(scn, SQLX):
    x = SQLX
    r = scn.task(state="RUNNING")
    for role in ("bp_orch", "bp_owner"):
        for outcome in (None, "cannot_complete"):
            assert x.sqlstate(role, "UPDATE tasks SET status = 'VERIFYING', finish_outcome = $2 WHERE id = $1", r.id, outcome) == "23514", (role, outcome)
    assert r.status == "RUNNING"
    # SUCCEEDED with cannot_complete: the CHECK also binds a forged row written with the guard bypassed
    v = scn.task(state="VERIFYING")
    st = x.sqlstate("bp_owner", "UPDATE tasks SET finish_outcome = 'cannot_complete' WHERE id = $1", v.id)
    assert st == "23514"
    # finish(completed) when the outcome cannot be recorded: the orchestrator's single UPDATE carries both columns
    assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'VERIFYING', finish_outcome = 'completed' WHERE id = $1", r.id) is None


@pytest.mark.tc("TC-15.11")
def test_one_active_task_per_profile_for_every_mix(scn, SQLX):
    x = SQLX
    # two tasks of one profile cannot both be RUNNING / AWAITING_APPROVAL / VERIFYING in any mix
    states = ("RUNNING", "AWAITING_APPROVAL", "VERIFYING")
    for first in states:
        for second in states:
            prof = scn.profile()
            ids = []
            for _ in range(2):
                r = x.one("bp_api", "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('x', $1, $2::jsonb, $3) RETURNING id", prof, LIMITS, scn.operator.id)
                ids.append(r["id"])
                x.run("bp_orch", "UPDATE tasks SET params = $2::jsonb, params_schema_version = '1' WHERE id = $1", r["id"], SCOPE_CUSTOMER)
            a, b = ids

            def to(task_id, state):
                x.run("bp_orch", "UPDATE tasks SET status = 'RUNNING', lease_owner = 'o', lease_expires_at = now() + interval '5 min' WHERE id = $1", task_id)
                if state == "VERIFYING":
                    x.run("bp_orch", "UPDATE tasks SET status = 'VERIFYING', finish_outcome = 'completed' WHERE id = $1", task_id)
                elif state == "AWAITING_APPROVAL":
                    x.run("bp_orch", "UPDATE tasks SET status = 'AWAITING_APPROVAL' WHERE id = $1", task_id)

            to(a, first)
            # the second task cannot even reach RUNNING while the first holds the slot
            st = x.sqlstate("bp_orch", "UPDATE tasks SET status = 'RUNNING', lease_owner = 'o2', lease_expires_at = now() + interval '5 min' WHERE id = $1", b)
            assert st == "23505", (first, second, st)
            assert "tasks_one_active_per_profile" in x.message("bp_orch")
            assert x.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", b) == "PENDING"
            if second != "RUNNING":  # the mix: the second state is exercised after the first terminates
                x.run("bp_api", "UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", a)
                to(b, second)
                assert x.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", b) == second


@pytest.mark.tc("TC-D.13")
def test_unique_indexes(scn, SQLX):
    x = SQLX
    # (created_by, idempotency_key): a violation for one operator, a reuse by another operator is fine
    other = scn.user("operator")
    def ins(user, key):
        return x.sqlstate("bp_api", "INSERT INTO tasks (instruction, target_profile, limits, created_by, idempotency_key, idempotency_request_hash) VALUES ('x', $1, $2::jsonb, $3, $4, repeat('a', 64))", scn.profile(), LIMITS, user.id, key)
    assert ins(scn.operator, "k1") is None
    assert ins(scn.operator, "k1") == "23505"
    assert ins(other, "k1") is None
    # approvals: one pending per task, step_id unique
    t = scn.task(state="RUNNING")
    s1, s2 = t.add_step(), t.add_step()
    def appr(step, h):
        return x.sqlstate("bp_orch", "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at) VALUES ($1, $2, 'sensitive_action', $3, 's', '{}'::jsonb, now() + interval '1 hour')", t.id, step, h)
    assert appr(s1, "a" * 64) is None
    assert appr(s2, "b" * 64) == "23505"  # approvals_one_pending_per_task
    assert "approvals_one_pending_per_task" in x.message("bp_orch")
    assert appr(s1, "c" * 64) == "23505"  # step_id unique
    # task_records: three uniques
    t2 = scn.task(state="RUNNING")
    a, b, c = t2.add_step(), t2.add_step(), t2.add_step()
    def rec(task, step, kind, rid):
        return x.sqlstate("bp_orch", "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) VALUES ($1, $2, $3, $4, now())", task.id, step, kind, rid)
    assert rec(t2, a, "customer", "100") is None
    assert rec(t2, a, "job", "5") == "23505"  # same step
    assert rec(t2, b, "customer", "101") == "23505"  # same (task, kind)
    assert "task_records_kind_once" in x.message("bp_orch")
    t3 = scn.task(state="RUNNING")
    d = t3.add_step()
    assert rec(t3, d, "customer", "100") == "23505"  # same (kind, record_id) across two tasks
    assert "task_records_record_uq" in x.message("bp_orch")
    assert rec(t2, c, "job", "7") is None
    assert x.val("bp_owner", "SELECT count(*) FROM task_records") == 2
