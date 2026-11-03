# ruff: noqa: E501
"""TC-A.26 - the orchestrator DB identity cannot forge an approval decision, a session, or credentials.

QA §4.2 A.26: members TC-25.3 and TC-6.17 run in tests/db/test_role_denials.py; this threat-model driver
re-asserts the decision surface from the ``bp_orch`` identity (direct approvals UPDATE, ``approval_decide``
EXECUTE, session INSERT, ``password_hash`` read) plus the ``bp_api`` UPDATE-approvals denial from TC-S.17's
list, and proves the rows stay untouched: the approval never leaves ``pending`` and the task never leaves
``AWAITING_APPROVAL``.
"""

from __future__ import annotations

import pytest

from tests.fixtures.plugins.db_roles import sha

pytestmark = [pytest.mark.db, pytest.mark.sec]


@pytest.mark.tc("TC-A.26", "TC-I.18", "TC-S.17")
def test_orchestrator_identity_cannot_forge_a_decision_or_a_session(scn, SQLX):
    x = SQLX
    t = scn.task(state="AWAITING_APPROVAL")
    op = scn.operator
    attempts = [
        ("bp_orch", "UPDATE approvals SET status = 'approved', decided_by = $2, decided_at = now() WHERE id = $1", (t.approval, op.id)),
        ("bp_orch", "UPDATE approvals SET status = 'approved' WHERE id = $1", (t.approval,)),
        ("bp_orch", "UPDATE approvals SET payload = '{}'::jsonb WHERE id = $1", (t.approval,)),
        ("bp_orch", "SELECT approval_decide($1, $2, $3, 'approve', $4, NULL)", (t.sess.token_hash, t.sess.csrf_hash, t.approval, t.phash)),
        ("bp_orch", "INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at) "
                    "VALUES ($1, $2, $3, 'operator', now() + interval '1 hour', now() + interval '8 hours')", (sha(b"forged-a"), sha(b"forged-b"), op.id)),
        ("bp_orch", "SELECT password_hash FROM users WHERE id = $1", (op.id,)),
        ("bp_api", "UPDATE approvals SET status = 'approved' WHERE id = $1", (t.approval,)),
        ("bp_api", "UPDATE approvals SET decided_by = $2 WHERE id = $1", (t.approval, op.id)),
    ]
    for role, sql, args in attempts:
        assert x.sqlstate(role, sql, *args) == "42501", sql[:70]
    assert x.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    assert t.status == "AWAITING_APPROVAL"
    assert x.val("bp_owner", "SELECT count(*) FROM sessions WHERE token_hash = $1", sha(b"forged-a")) == 0
    assert x.val("bp_owner", "SELECT count(*) FROM approvals WHERE status <> 'pending'") == 0
