# ruff: noqa: E501
"""The forged-audit matrix of TC-D.24, shared with tests/safety/test_st47_audit_append_allowlist.py (TC-S.47).

``run_matrix`` drives every forbidden ``audit_append`` combination through a callable ``attempt(role, chain, task,
actor, etype, payload, user) -> sqlstate | None`` so the same matrix runs through raw connections and through the
application database layer (``browserpilot.db.audit.append`` on a bp_api / bp_orch engine).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from browserpilot.db.models import SYSTEM_CHAIN_ID

from tests.fixtures.plugins.db_roles import Scenario, Sqlx

Attempt = Callable[[str, uuid.UUID | None, str, str, dict, uuid.UUID | None], str | None]

NEVER_VIA_APPEND = ("approval.decided", "approval.expired", "approval.cancelled", "approval.invalid_attempt", "verification.completed")
ACTORS = ("user", "verifier", "system")
API_ORIGINATED = ("auth.login_succeeded", "access.denied", "task.created")
ORCH_ORIGINATED = ("action.dispatched", "model.called")


def raw_attempt(x: Sqlx, task_id: uuid.UUID) -> Attempt:
    def attempt(role, task, actor, etype, payload, user):  # noqa: ANN001
        return x.sqlstate(role, "SELECT audit_append($1, $2, NULL, $3::actor_type, $4::audit_event_type, $5::jsonb, $6)", task or SYSTEM_CHAIN_ID, task, actor, etype, payload, user)

    return attempt


def event_count(x: Sqlx) -> int:
    return int(x.val("bp_owner", "SELECT count(*) FROM audit_events"))


def chain_ok(x: Sqlx, chain: uuid.UUID) -> bool:
    r = x.one("bp_owner", "SELECT ok, events FROM audit_verify_chain($1)", chain)
    return bool(r and r["ok"])


def run_matrix(scn: Scenario, x: Sqlx, attempt_for: Callable[[uuid.UUID], Attempt]) -> tuple[list[str], int]:
    """Returns (problems, number of refused combinations). Every refusal must be insufficient_privilege (42501),
    write nothing, and leave the chain verifiable."""
    t = scn.task(state="RUNNING")
    attempt = attempt_for(t.id)
    problems: list[str] = []
    refused = 0

    def must_refuse(role, actor, etype, user=None, label=""):  # noqa: ANN001
        nonlocal refused
        before = event_count(x)
        st = attempt(role, t.id, actor, etype, {"k": 1}, user)
        refused += 1
        if st != "42501":
            problems.append(f"{label or role} {etype}/{actor} user={user}: sqlstate {st}")
        if event_count(x) != before:
            problems.append(f"{label or role} {etype}/{actor}: wrote a row")

    # 1. approval.* and verification.completed: no role, no actor
    for role in ("bp_orch", "bp_api"):
        for etype in NEVER_VIA_APPEND:
            for actor in ACTORS:
                must_refuse(role, actor, etype)
    # 2. bp_orch with an api-originated type, 3. bp_api with an orchestrator-originated type
    for etype in API_ORIGINATED:
        for actor in ("user", "system"):
            must_refuse("bp_orch", actor, etype)
    for etype in ORCH_ORIGINATED:
        for actor in ("system", "agent"):
            must_refuse("bp_api", actor, etype)
    # 4. bp_orch with any non-NULL actor_user_id (an allowed type, a live operator)
    op = scn.operator
    for etype, actor in (("task.state_changed", "system"), ("action.dispatched", "system"), ("task.params_extracted", "system")):
        must_refuse("bp_orch", actor, etype, op.id)
    # 5. bp_api with an actor_user_id of a disabled user (live session), of a user without a live session, of an unknown id
    dis = scn.user("operator")
    scn.session(dis)
    x.run("bp_owner", "UPDATE users SET disabled = true WHERE id = $1", dis.id)
    nosess = scn.user("operator")
    expired = scn.user("operator")
    es = scn.session(expired)
    x.run("bp_owner", "UPDATE sessions SET idle_expires_at = now() - interval '1 minute' WHERE token_hash = $1", es.token_hash)
    revoked = scn.user("operator")
    rs = scn.session(revoked)
    x.run("bp_api", "UPDATE sessions SET revoked_at = now() WHERE token_hash = $1", rs.token_hash)
    for who in (dis.id, nosess.id, expired.id, revoked.id, uuid.uuid4()):
        must_refuse("bp_api", "user", "auth.login_succeeded", who)
    # 6. bp_verifier has no EXECUTE on audit_append at all
    before = event_count(x)
    st = x.sqlstate("bp_verifier", "SELECT audit_append($1, $1, NULL, 'verifier', 'verification.completed', '{}'::jsonb, NULL)", t.id)
    refused += 1
    if st != "42501" or event_count(x) != before:
        problems.append(f"bp_verifier audit_append: {st}")
    # 7. audit_write is executable by no application role; the policy table is neither readable nor writable
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        before = event_count(x)
        st = x.sqlstate(role, "SELECT audit_write($1, $1, NULL, 'system', 'task.state_changed', '{}'::jsonb, NULL)", t.id)
        refused += 1
        if st != "42501" or event_count(x) != before:
            problems.append(f"{role} audit_write: {st}")
        for sql in ("SELECT * FROM audit_type_policy", "INSERT INTO audit_type_policy VALUES ('bp_api', 'approval.decided', 'user')",
                    "UPDATE audit_type_policy SET caller_role = 'bp_api'", "DELETE FROM audit_type_policy"):
            if x.sqlstate(role, sql) != "42501":
                problems.append(f"{role} policy table: {sql}")
    # legitimate calls succeed (positive controls)
    live = scn.operator
    ok1 = attempt("bp_api", t.id, "user", "auth.login_succeeded", {"username_sha256": "x"}, live.id)
    ok2 = attempt("bp_api", None, "user", "access.denied", {"route": "/x"}, None)  # unauthenticated request: NULL actor
    ok3 = attempt("bp_orch", t.id, "system", "action.dispatched", {"step": 1}, None)
    for name, st in (("api login", ok1), ("api access.denied", ok2), ("orch dispatched", ok3)):
        if st is not None:
            problems.append(f"legitimate {name} refused: {st}")
    # the chain is still verifiable after every refused call
    if not chain_ok(x, t.id):
        problems.append("task chain does not verify")
    return problems, refused
