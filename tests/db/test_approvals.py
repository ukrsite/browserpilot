# ruff: noqa: E501
"""approval_decide / approval_expire / approval_cancel_pending and the approvals guards.

TC-6.18, TC-23.3, TC-23.7   decision refused for a bad, expired, wrong-role or demoted session
TC-D.12                     approvals_guard (immutability, consume rules, who may leave pending)
TC-25.9                     approvals_insert_guard
TC-25.17                    cancel_pending needs a closed task; incomplete pass; decide on an expired approval
TC-D.13 (approvals part is in test_task_guards)
"""

from __future__ import annotations

import os

import pytest

from tests.fixtures.plugins.db_roles import sha

pytestmark = pytest.mark.db


def _unchanged(x, t):
    assert t.status == "AWAITING_APPROVAL"
    assert x.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.decided'", t.id) == 0


def _bad_session_cases(scn, x, t):
    """token/csrf hashes that must never decide: returns {name: (result, expected_in)}"""
    out = {}
    # unknown token
    out["unknown"] = (t.decide(sess=type(t.sess)(t.user, os.urandom(32), t.sess.csrf, "operator")), {"unauthenticated"})
    # csrf mismatch
    out["csrf"] = (t.decide(sess=type(t.sess)(t.user, t.sess.token, os.urandom(32), "operator")), {"unauthenticated"})
    # revoked
    s = scn.session(t.user)
    x.run("bp_api", "UPDATE sessions SET revoked_at = now() WHERE token_hash = $1", s.token_hash)
    out["revoked"] = (t.decide(sess=s), {"unauthenticated"})
    # idle-expired and absolute-expired
    s = scn.session(t.user)
    x.run("bp_owner", "UPDATE sessions SET idle_expires_at = now() - interval '1 minute' WHERE token_hash = $1", s.token_hash)
    out["idle_expired"] = (t.decide(sess=s), {"unauthenticated"})
    s = scn.session(t.user)
    x.run("bp_owner", "UPDATE sessions SET created_at = now() - interval '9 hours', absolute_expires_at = now() - interval '1 hour', idle_expires_at = now() - interval '1 hour' WHERE token_hash = $1", s.token_hash)
    out["absolute_expired"] = (t.decide(sess=s), {"unauthenticated"})
    # auditor session (its own user and role)
    aud = scn.user("auditor")
    out["auditor"] = (t.decide(sess=scn.session(aud)), {"forbidden"})
    # an operator user whose session role was recorded as auditor
    op2 = scn.user("operator")
    out["session_role_auditor"] = (t.decide(sess=scn.session(op2, role="auditor")), {"forbidden"})
    # demoted after session creation
    op3 = scn.user("operator")
    s3 = scn.session(op3)
    x.run("bp_owner", "UPDATE users SET role = 'auditor' WHERE id = $1", op3.id)
    out["demoted"] = (t.decide(sess=s3), {"forbidden"})
    # disabled after session creation
    op4 = scn.user("operator")
    s4 = scn.session(op4)
    x.run("bp_owner", "UPDATE users SET disabled = true WHERE id = $1", op4.id)
    out["disabled"] = (t.decide(sess=s4), {"unauthenticated"})
    return out


@pytest.mark.tc("TC-6.18")
def test_decision_refused_for_bad_sessions(scn, SQLX):
    t = scn.task(state="AWAITING_APPROVAL")
    cases = _bad_session_cases(scn, SQLX, t)
    for name, (got, allowed) in cases.items():
        assert got in allowed, (name, got)
    _unchanged(SQLX, t)
    # the legitimate operator still decides (the web layer cannot override: nothing above changed state)
    assert t.decide("approve") == "approved"


@pytest.mark.tc("TC-23.3")
def test_auditor_session_cannot_decide_at_the_database(scn, SQLX):
    t = scn.task(state="AWAITING_APPROVAL")
    aud = scn.user("auditor")
    se = scn.session(aud)
    for decision in ("approve", "reject"):
        assert t.decide(decision, sess=se) == "forbidden"
    _unchanged(SQLX, t)


@pytest.mark.tc("TC-23.7")
def test_demoted_operator_cannot_decide_with_the_old_session(scn, SQLX):
    t = scn.task(state="AWAITING_APPROVAL")
    op = scn.user("operator")
    se = scn.session(op)
    SQLX.run("bp_owner", "UPDATE users SET role = 'auditor' WHERE id = $1", op.id)
    assert t.decide("approve", sess=se) == "forbidden"
    _unchanged(SQLX, t)
    # a fresh role flip back does not revive a session whose frozen role was operator while the user is operator again
    SQLX.run("bp_owner", "UPDATE users SET role = 'operator' WHERE id = $1", op.id)
    assert t.decide("approve", sess=se) == "approved"


@pytest.mark.tc("TC-D.12")
def test_approvals_guard(scn, SQLX):
    x = SQLX
    # --- pending row: payload and hash immutable; status leaves pending only inside the functions
    t = scn.task(state="AWAITING_APPROVAL")
    for role, expect in (("bp_orch", "42501"), ("bp_api", "42501"), ("bp_owner", "23514")):
        assert x.sqlstate(role, "UPDATE approvals SET action_payload_hash = repeat('f', 64) WHERE id = $1", t.approval) == expect, role
        assert x.sqlstate(role, "UPDATE approvals SET payload = '{\"x\":1}'::jsonb WHERE id = $1", t.approval) == expect, role
    for role in ("bp_orch", "bp_api", "bp_owner"):
        # status / decided_by / decided_at directly: refused (privileges for the app roles, the guard for a direct owner session)
        assert x.sqlstate(role, "UPDATE approvals SET status = 'approved', decided_by = $2, decided_at = now() WHERE id = $1", t.approval, t.user.id) in ("42501", "23514"), role
        assert x.sqlstate(role, "UPDATE approvals SET status = 'expired' WHERE id = $1", t.approval) in ("42501", "23514"), role
    # decided_by must be an enabled operator: even where the status guard is passed (a superuser acting as bp_owner)
    aud = scn.user("auditor")
    dis = scn.user("operator", disabled=True)
    for bad in (aud.id, dis.id):
        st = x.sqlstate("postgres", "WITH s AS (SELECT set_config('role', 'bp_owner', true)) UPDATE approvals SET status = 'approved', decided_by = $2, decided_at = now() FROM s WHERE id = $1", t.approval, bad)
        assert st == "42501", (bad, st)
    _unchanged(x, t)
    # --- decide: the row becomes immutable
    assert t.decide("approve") == "approved"
    row = x.one("bp_owner", "SELECT * FROM approvals WHERE id = $1", t.approval)
    assert row["status"] == "approved" and row["decided_by"] == t.user.id and row["consumed_at"] is None
    for assignment in ("status = 'rejected'", "action_payload_hash = repeat('e', 64)", "payload = '{\"y\":1}'::jsonb",
                       f"decided_by = '{scn.user('operator').id}'", "decided_at = now() + interval '1 day'", "expires_at = expires_at + interval '1 day'"):
        st = x.sqlstate("bp_owner", f"UPDATE approvals SET {assignment} WHERE id = $1", t.approval)
        assert st == "23514", (assignment, st)
    # --- consume: only bp_orch, NULL -> timestamp once, only while the task is RUNNING
    assert x.sqlstate("bp_owner", "UPDATE approvals SET consumed_at = now() WHERE id = $1", t.approval) in ("42501",)
    assert x.sqlstate("bp_api", "UPDATE approvals SET consumed_at = now() WHERE id = $1", t.approval) == "42501"
    assert x.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() WHERE id = $1 AND consumed_at IS NULL", t.approval) is None
    assert x.val("bp_owner", "SELECT consumed_at FROM approvals WHERE id = $1", t.approval) is not None
    assert x.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() + interval '1 hour' WHERE id = $1", t.approval) == "23514"  # once
    assert x.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = NULL WHERE id = $1", t.approval) == "23514"
    # consume only on an approved row
    t2 = scn.task(state="AWAITING_APPROVAL")
    assert t2.decide("reject") == "rejected"
    assert x.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() WHERE id = $1", t2.approval) in ("23514",)
    # consume only while the task is RUNNING
    t3 = scn.task(state="AWAITING_APPROVAL")
    assert t3.decide("approve") == "approved"
    t3.to_cancelled()
    assert x.sqlstate("bp_orch", "UPDATE approvals SET consumed_at = now() WHERE id = $1", t3.approval) == "23514"
    assert x.val("bp_owner", "SELECT consumed_at FROM approvals WHERE id = $1", t3.approval) is None


@pytest.mark.tc("TC-25.9")
def test_approvals_insert_guard(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    step = t.add_step()

    def ins(role, task, step_id, cols="", vals=""):
        return x.sqlstate(role, f"INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at{cols}) "
                          f"VALUES ($1, $2, 'sensitive_action', $3, 's', '{{}}'::jsonb, now() + interval '1 hour'{vals})", task, step_id, "a" * 64)

    variants = {
        "status": (", status", ", 'approved'"),
        "decided_by": (", decided_by", f", '{t.user.id}'"),
        "decided_at": (", decided_at", ", now()"),
        "consumed_at": (", consumed_at", ", now()"),
        "decision_reason": (", decision_reason", ", 'x'"),
    }
    for role, expect in (("bp_api", "42501"), ("bp_orch", "23514"), ("bp_owner", "23514")):
        for name, (cols, vals) in variants.items():
            st = ins(role, t.id, step, cols, vals)
            # the CHECK approvals_decision_consistency may speak first for a half-filled decision, both are rejections
            assert st in (expect, "23514"), (role, name, st)
            assert st is not None
    # a task that is not RUNNING
    for state in ("PENDING", "AWAITING_APPROVAL", "VERIFYING"):
        other = scn.task(state=state)
        # a step belongs to a task: use a step of that task (PENDING has none: insert one as bp_orch)
        sid = other.add_step()
        assert ins("bp_orch", other.id, sid) == "23514", state
        assert ins("bp_owner", other.id, sid) == "23514", state
    assert x.val("bp_owner", "SELECT count(*) FROM approvals WHERE task_id = $1", t.id) == 0
    # valid pending insert for a RUNNING task passes (positive control), as bp_orch and as bp_owner
    assert ins("bp_orch", t.id, step) is None
    t2 = scn.task(state="RUNNING")
    assert ins("bp_owner", t2.id, t2.add_step()) is None


@pytest.mark.tc("TC-25.17")
def test_cancel_pending_needs_closed_task_and_incomplete_pass_is_refused(scn, SQLX):
    x = SQLX
    # approval_cancel_pending on a RUNNING task is rejected, for both roles that may call it
    t = scn.task(state="RUNNING")
    for role in ("bp_api", "bp_orch"):
        assert x.sqlstate(role, "SELECT approval_cancel_pending($1, 'task_cancelled')", t.id) == "23514"
    for why in ("other", "", "TASK_CANCELLED"):
        assert x.sqlstate("bp_orch", "SELECT approval_cancel_pending($1, $2)", t.id, why) == "23514"
    # verifier_complete: a pass lacking a required check is refused even from the verifier session
    for scope, params, checks in (
        ("invoice", {"scope": "invoice", "customer": {}, "job": {}, "invoice": {}}, [{"record": "customer", "check": "exists_unique", "status": "pass"}, {"record": "job", "check": "exists_unique", "status": "pass"}]),
        ("job", {"scope": "job", "customer": {}, "job": {}}, [{"record": "customer", "check": "exists_unique", "status": "pass"}]),
        ("customer", {"scope": "customer", "customer": {}}, [{"record": "job", "check": "exists_unique", "status": "pass"}]),
    ):
        v = scn.task()
        v.set_params(params).to_verifying()
        st = x.sqlstate("bp_verifier", "SELECT verifier_complete($1, 'pass', false, $2::jsonb, 'v', now())", v.id, checks)
        assert st == "23514", (scope, st)
        assert v.status == "VERIFYING"
        assert x.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", v.id) == 0
    # approval_decide on an expired approval returns 'expired' (not 'already_decided'), the task fails APPROVAL_EXPIRED
    a = scn.task(state="AWAITING_APPROVAL")
    x.run("bp_owner", "UPDATE approvals SET requested_at = requested_at - interval '3 hours', expires_at = expires_at - interval '3 hours' WHERE id = $1", a.approval)
    assert a.decide("approve") == "expired"
    assert a.status == "FAILED" and a.row()["failure_reason"] == "APPROVAL_EXPIRED"
    assert x.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", a.approval) == "expired"
    assert a.decide("approve") == "expired"  # a second late decision still answers expired, never already_decided
    kinds = [r["payload"]["attempt"] for r in x.run("bp_owner", "SELECT payload FROM audit_events WHERE task_id = $1 AND event_type = 'approval.invalid_attempt' ORDER BY seq", a.id)]
    assert kinds == ["expired"]
    # and the sweeper path agrees on an expired-then-swept approval
    b = scn.task(state="AWAITING_APPROVAL")
    x.run("bp_owner", "UPDATE approvals SET requested_at = requested_at - interval '3 hours', expires_at = expires_at - interval '3 hours' WHERE id = $1", b.approval)
    assert x.val("bp_orch", "SELECT approval_expire($1)", b.approval) is True
    assert x.val("bp_orch", "SELECT approval_expire($1)", b.approval) is False  # idempotent: nothing left to expire
    assert b.decide("reject") == "expired"
    assert sha(b"x")  # helper import kept for the session fixtures
