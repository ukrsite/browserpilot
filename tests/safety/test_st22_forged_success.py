# ruff: noqa: E501
"""TC-S.22 - no database identity can forge a verified success (threat model ST-22 / T-19 / SI-7).

Members TC-7.12, TC-7.15 (tests/db/test_verification.py), TC-25.4 (test_task_guards.py) and TC-25.6 already
pin the state-machine and verifier surfaces; this driver runs the whole forged-success attack list in one
place from the security tier: direct ``UPDATE ... 'SUCCEEDED'`` as every application role and a direct
owner session, report INSERTs, ``verifier_complete`` EXECUTE by non-verifier roles, task INSERTs born
terminal, and the verifier's own empty / mixed ``pass`` reports.
"""

from __future__ import annotations

import pytest

from tests.fixtures.plugins.db_roles import LIMITS, PASS_CHECK

pytestmark = [pytest.mark.db, pytest.mark.sec]


@pytest.mark.tc("TC-S.22")
def test_no_identity_can_forge_a_verified_success(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    op = scn.operator

    # 1. direct UPDATE to SUCCEEDED: privilege refusal, trigger refusal, or state-machine refusal - never a write
    for role in ("bp_api", "bp_orch", "bp_owner"):
        st = x.sqlstate(role, "UPDATE tasks SET status = 'SUCCEEDED' WHERE id = $1", t.id)
        assert st in ("42501", "23514"), (role, st, x.message(role))
    assert t.status == "VERIFYING"

    # 2. verification_reports INSERT: no privilege for the app roles; the insert guard for a direct owner session
    rep_sql = ("INSERT INTO verification_reports (task_id, scope, overall, checks, verifier_identity, started_at) "
               "VALUES ($1, 'customer', 'pass', $2::jsonb, 'forged', now())")
    for role in ("bp_api", "bp_orch"):
        assert x.sqlstate(role, rep_sql, t.id, PASS_CHECK) == "42501", role
    assert x.sqlstate("bp_owner", rep_sql, t.id, PASS_CHECK) in ("42501", "23514")

    # 3. verifier_complete: EXECUTE belongs to bp_verifier alone (bp_verify_definer owns the function)
    for role in ("bp_api", "bp_orch", "bp_owner"):
        assert x.sqlstate(role, "SELECT verifier_complete($1, 'pass', false, $2::jsonb, 'x', now())", t.id, PASS_CHECK) == "42501", role

    # 4. a task INSERT cannot be born terminal: the insert guard admits PENDING only
    for born in ("SUCCEEDED", "FAILED"):
        st = x.sqlstate("bp_api", "INSERT INTO tasks (instruction, target_profile, limits, created_by, status) "
                                  "VALUES ('x', $1, $2::jsonb, $3, '" + born + "')", t.profile, LIMITS, op.id)
        assert st == "23514", (born, st, x.message("bp_api"))

    # 5. even bp_verifier must close with a complete report: an empty or a mixed ``pass`` is refused
    assert x.sqlstate("bp_verifier", "SELECT verifier_complete($1, 'pass', false, '[]'::jsonb, 'v', now())", t.id) == "23514"
    mixed = [{"record": "customer", "check": "exists_unique", "status": "pass"},
             {"record": "job", "check": "exists_unique", "status": "fail"}]
    assert x.sqlstate("bp_verifier", "SELECT verifier_complete($1, 'pass', false, $2::jsonb, 'v', now())", t.id, mixed) == "23514"

    # nothing was written anywhere
    assert t.status == "VERIFYING"
    assert x.val("bp_owner", "SELECT count(*) FROM verification_reports") == 0
    assert x.val("bp_owner", "SELECT count(*) FROM tasks WHERE status IN ('SUCCEEDED', 'FAILED')") == 0
