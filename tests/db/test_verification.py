# ruff: noqa: E501
"""verification_reports and verifier_complete.

TC-7.15   a pass report that is empty, mixed or lacking a required check is rejected
TC-D.14   unique per task, immutable, CHECKs vr_pass_all_checks_pass / vr_violation_implies_fail / vr_checks_array
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.db

PASS = {"record": "customer", "check": "exists_unique", "status": "pass"}
FAIL = {"record": "customer", "check": "exists_unique", "status": "fail"}
CALL = "SELECT verifier_complete($1, $2::verification_overall, $3, $4::jsonb, 'v-1', now())"
DEFINER_INSERT = (
    "INSERT INTO verification_reports (task_id, scope, overall, safety_violation, checks, verifier_identity, started_at) "
    "VALUES ($1, 'customer', $2::verification_overall, $3, $4::jsonb, 'v', now())"
)


def _as_definer(x, task_id, sql, *args):
    """Superuser acting as the definer role (the only role the insert guard lets write a report), for the CHECKs."""
    return x.conn("postgres").attempt_tx([("SET LOCAL ROLE bp_verify_definer", ()), (sql, (task_id, *args))])


@pytest.mark.tc("TC-7.15")
def test_empty_mixed_or_incomplete_pass_is_rejected(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    for label, checks in (
        ("empty", []),
        ("failing check among passes", [PASS, FAIL]),
        ("lacks required customer check", [{"record": "job", "check": "exists_unique", "status": "pass"}]),
        ("unreadable", [{**PASS, "status": "unreadable"}]),
        ("missing", [{**PASS, "status": "missing"}]),
    ):
        st = x.sqlstate("bp_verifier", CALL, t.id, "pass", False, checks)
        assert st == "23514", (label, st)
        assert t.status == "VERIFYING", label
        assert x.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id) == 0, label
    # a pass that carries a safety violation is refused by vr_violation_implies_fail
    assert x.sqlstate("bp_verifier", CALL, t.id, "pass", True, [PASS]) == "23514"
    assert t.status == "VERIFYING"
    # a correct pass, then a second completion is a no-op (already terminal)
    assert x.val("bp_verifier", CALL, t.id, "pass", False, [PASS]) is True
    assert t.status == "SUCCEEDED"
    assert x.val("bp_verifier", CALL, t.id, "fail", False, [FAIL]) is False
    assert x.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id) == 1


@pytest.mark.tc("TC-D.14")
def test_report_uniqueness_immutability_and_checks(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    assert t.complete("pass")
    rid = x.val("bp_owner", "SELECT id FROM verification_reports WHERE task_id = $1", t.id)
    # UPDATE, DELETE, TRUNCATE denied for everybody (grants for the app roles, the ENABLE ALWAYS trigger for the owner)
    for role in ("bp_api", "bp_orch", "bp_verifier", "bp_owner"):
        for sql in ("UPDATE verification_reports SET overall = 'fail' WHERE id = $1", "DELETE FROM verification_reports WHERE id = $1"):
            assert x.sqlstate(role, sql, rid) == "42501", (role, sql)
        assert x.sqlstate(role, "TRUNCATE verification_reports") == "42501", role
    assert x.sqlstate("postgres", "UPDATE verification_reports SET overall = 'fail' WHERE id = $1", rid) == "42501"  # a superuser too (ENABLE ALWAYS)
    # unique per task: a second report for the same task (acting as the definer) is a unique violation
    assert _as_definer(x, t.id, DEFINER_INSERT, "pass", False, [PASS]) == "23505"
    # the CHECKs, exercised directly as the definer on fresh tasks
    for label, args, expect in (
        ("pass with empty checks", ("pass", False, []), "23514"),
        ("pass with a failing check", ("pass", False, [PASS, FAIL]), "23514"),
        ("violation with pass", ("pass", True, [PASS]), "23514"),
        ("checks not an array", ("fail", False, {"record": "customer"}), "23514"),
        ("fail with failing check", ("fail", False, [FAIL]), None),
    ):
        v = scn.task(state="VERIFYING")
        assert _as_definer(x, v.id, DEFINER_INSERT, *args) == expect, label
    # the insert guard: even the owner cannot write a report outside verifier_complete
    v = scn.task(state="VERIFYING")
    assert x.sqlstate("bp_owner", DEFINER_INSERT, v.id, "pass", False, [PASS]) == "42501"
    assert x.sqlstate("postgres", DEFINER_INSERT, v.id, "pass", False, [PASS]) == "42501"
