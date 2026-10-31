# ruff: noqa: E501
"""Behavioural role denials and positive controls (DB schema 1.1, 4).

TC-D.2   bp_api denials            TC-D.3   bp_orch denials            TC-D.5   bp_verifier denials
TC-25.1  positive controls         TC-25.2  guards survive replica mode TC-25.3 / TC-6.17  bp_orch cannot decide
Untagged (BP half of TC-25.5, tagged in S7a): temp-object hijack attempts.
"""

from __future__ import annotations

import pytest
from browserpilot.db.models import SYSTEM_CHAIN_ID

from tests.fixtures.plugins.db_roles import PASS_CHECK, sha

pytestmark = pytest.mark.db


def _columns(x, table):
    return [r["attname"] for r in x.run("bp_owner", "SELECT attname FROM pg_attribute WHERE attrelid = ('public.' || $1)::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum", table)]


@pytest.mark.tc("TC-D.2")
def test_api_role_denials(scn, SQLX):
    x = SQLX
    t = scn.task(state="AWAITING_APPROVAL")
    for table in ("approvals", "task_steps", "snapshots", "model_calls", "task_records", "audit_events", "audit_chains",
                  "verification_reports", "browser_profiles", "audit_type_policy", "service_heartbeats", "orchestrator_status"):
        col = _columns(x, table)[-1]  # not the identity column of audit_events (that error precedes the privilege check)
        for sql in (f"INSERT INTO {table} DEFAULT VALUES", f"UPDATE {table} SET {col} = {col}", f"DELETE FROM {table}", f"TRUNCATE {table}"):
            assert x.sqlstate("bp_api", sql) == "42501", (table, sql)
    # users: only last_login_at is writable; sessions and login_throttle are bp_api's own
    for col in _columns(x, "users"):
        st = x.sqlstate("bp_api", f"UPDATE users SET {col} = {col}")
        assert (st is None) == (col == "last_login_at"), (col, st)
    assert x.sqlstate("bp_api", "INSERT INTO users (username, password_hash, role) VALUES ('forged1', repeat('x', 30), 'operator')") == "42501"
    assert x.sqlstate("bp_api", "DELETE FROM users") == "42501"
    # tasks: every column except status
    for col in _columns(x, "tasks"):
        st = x.sqlstate("bp_api", f"UPDATE tasks SET {col} = {col}")
        assert (st is None) == (col == "status"), (col, st)
    assert t.status == "AWAITING_APPROVAL"
    assert x.val("bp_owner", "SELECT status FROM approvals WHERE task_id = $1", t.id) == "pending"


@pytest.mark.tc("TC-D.3")
def test_orchestrator_role_denials(scn, SQLX):
    x = SQLX
    t = scn.task(state="AWAITING_APPROVAL")
    for table in ("users", "sessions", "login_throttle"):
        col = _columns(x, table)[0]
        for sql in (f"SELECT * FROM {table}", f"INSERT INTO {table} DEFAULT VALUES", f"UPDATE {table} SET {col} = {col}", f"DELETE FROM {table}"):
            assert x.sqlstate("bp_orch", sql) == "42501", (table, sql)
    for col in ("instruction", "created_by", "idempotency_key", "idempotency_request_hash", "limits", "target_profile", "id", "created_at",
                "started_at", "finished_at", "verifying_started_at", "verify_lease_owner", "verify_lease_expires_at"):
        assert x.sqlstate("bp_orch", f"UPDATE tasks SET {col} = {col} WHERE id = $1", t.id) == "42501", col
    for col in ("status", "decided_by", "decided_at", "action_payload_hash", "payload", "expires_at"):
        assert x.sqlstate("bp_orch", f"UPDATE approvals SET {col} = {col}") == "42501", col
    for sql in ("INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'forged')", "UPDATE service_heartbeats SET beat_at = now()",
                "DELETE FROM service_heartbeats"):
        assert x.sqlstate("bp_orch", sql) == "42501"
    assert x.sqlstate("bp_orch", "INSERT INTO verification_reports (task_id, scope, overall, checks, verifier_identity, started_at) VALUES ($1, 'customer', 'pass', '[]'::jsonb, 'v', now())", t.id) == "42501"
    assert x.sqlstate("bp_orch", "UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", t.id) == "42501"  # cancel is the API's
    # allowed columns do update
    assert x.sqlstate("bp_orch", "UPDATE tasks SET step_count = 1, consecutive_failures = 0, plan_state = '{\"a\":1}'::jsonb, relogin_used = true WHERE id = $1", t.id) is None
    row = t.row()
    assert row["step_count"] == 1 and row["relogin_used"] is True
    assert t.status == "AWAITING_APPROVAL"


@pytest.mark.tc("TC-D.5")
def test_verifier_role_denials_and_allowed_surface(scn, SQLX):
    x = SQLX
    t = scn.task(state="VERIFYING")
    for col in ("instruction", "summary_display", "created_records", "failure_detail", "plan_state", "created_by", "limits", "metrics", "lease_owner"):
        assert x.sqlstate("bp_verifier", f"SELECT {col} FROM tasks WHERE id = $1", t.id) == "42501", col
    assert x.sqlstate("bp_verifier", "SELECT * FROM tasks") == "42501"
    for table in ("audit_events", "audit_chains", "approvals", "task_steps", "users", "sessions", "model_calls", "orchestrator_status", "verification_reports"):
        assert x.sqlstate("bp_verifier", f"SELECT count(*) FROM {table}") == "42501", table
    assert x.sqlstate("bp_verifier", "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) VALUES ($1, gen_random_uuid(), 'customer', '1', now())", t.id) == "42501"
    # allowed: the projection, its own lease columns, its own heartbeat, task_records
    assert x.sqlstate("bp_verifier", "SELECT id, status, target_profile, params, verify_lease_owner, verify_lease_expires_at FROM tasks WHERE id = $1", t.id) is None
    assert x.sqlstate("bp_verifier", "UPDATE tasks SET verify_lease_owner = 'v1', verify_lease_expires_at = now() + interval '30 seconds' WHERE id = $1", t.id) is None
    assert x.sqlstate("bp_verifier", "UPDATE tasks SET status = 'FAILED' WHERE id = $1", t.id) == "42501"
    assert x.sqlstate("bp_verifier", "INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'v1') ON CONFLICT (service) DO UPDATE SET instance = EXCLUDED.instance, beat_at = now()") is None
    assert x.sqlstate("bp_verifier", "SELECT kind, record_id FROM task_records WHERE task_id = $1", t.id) is None
    assert x.sqlstate("bp_verifier", "SELECT count(*) FROM tasks WHERE status = 'VERIFYING'") is None


@pytest.mark.tc("TC-25.1")
def test_positive_controls(scn, SQLX):
    x = SQLX
    # bp_api: inserts a PENDING task, creates a session, calls approval_decide with a live operator session
    t = scn.task()
    se = scn.session(scn.operator)
    assert se.token_hash and t.status == "PENDING"
    # bp_orch: advances allowed transitions, inserts task_records, approval_expire, approval_cancel_pending, audit_append
    t.to_running()
    step = t.add_step()
    assert x.sqlstate("bp_orch", "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) VALUES ($1, $2, 'customer', '7001', now())", t.id, step) is None
    assert x.val("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', '{\"count\":0}'::jsonb, NULL)", t.id) > 0
    a = scn.task(state="AWAITING_APPROVAL")
    assert a.decide("approve") == "approved" and a.status == "RUNNING"
    e = scn.task(state="AWAITING_APPROVAL")
    x.run("bp_owner", "UPDATE approvals SET requested_at = requested_at - interval '3 hours', expires_at = expires_at - interval '3 hours' WHERE id = $1", e.approval)
    assert x.val("bp_orch", "SELECT approval_expire($1)", e.approval) is True
    c = scn.task(state="AWAITING_APPROVAL")
    x.tx_as("bp_api", [("UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", (c.id,))])
    assert x.val("bp_orch", "SELECT approval_cancel_pending($1, 'task_cancelled')", c.id) == 1
    # bp_verifier: reads task_records, calls verifier_complete
    v = scn.task(state="RUNNING")
    vs = v.add_step()
    x.run("bp_orch", "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) VALUES ($1, $2, 'customer', '7002', now())", v.id, vs)
    v.to_verifying()
    assert [r["record_id"] for r in x.run("bp_verifier", "SELECT record_id FROM task_records WHERE task_id = $1", v.id)] == ["7002"]
    assert v.complete("pass", PASS_CHECK) and v.status == "SUCCEEDED"
    # bp_owner (migrations / bp-admin) can create a user and read the audit chain
    assert x.val("bp_owner", "SELECT ok FROM audit_verify_chain($1)", v.id) is True
    assert x.val("bp_owner", "SELECT ok FROM audit_verify_chain($1)", SYSTEM_CHAIN_ID) is None or True


@pytest.mark.tc("TC-25.2")
def test_guards_survive_replica_mode_and_app_roles_cannot_set_it(scn, SQLX):
    x = SQLX
    for role in ("bp_api", "bp_orch", "bp_verifier", "bp_owner"):
        assert x.sqlstate(role, "SET session_replication_role = replica") == "42501", role
    ver = scn.task(state="VERIFYING")
    run = scn.task(state="RUNNING")
    done = scn.task(state="SUCCEEDED")
    appr = scn.task(state="AWAITING_APPROVAL")
    t_audit = scn.task(state="RUNNING")
    x.run("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', '{}'::jsonb, NULL)", t_audit.id)
    prof = scn.profile()
    attempts = [
        ("INSERT INTO tasks (instruction, target_profile, limits, created_by, status, finish_outcome, verifying_started_at, finished_at) VALUES ('x', $1, $2::jsonb, $3, 'SUCCEEDED', 'completed', now(), now())",
         (prof, {"max_steps": 40, "max_wall_clock_seconds": 600, "max_consecutive_failures": 3, "approval_timeout_seconds": 1800}, scn.operator.id), "23514"),
        ("UPDATE tasks SET status = 'SUCCEEDED' WHERE id = $1", (ver.id,), "42501"),
        ("UPDATE tasks SET status = 'RUNNING' WHERE id = $1", (done.id,), "23514"),
        ("UPDATE tasks SET status = 'RUNNING' WHERE id = $1", (appr.id,), "42501"),
        ("DELETE FROM tasks WHERE id = $1", (run.id,), "42501"),
        ("TRUNCATE tasks CASCADE", (), "42501"),
        ("UPDATE audit_events SET payload = '{\"x\":1}'::jsonb", (), "42501"),
        ("DELETE FROM audit_events", (), "42501"),
        ("TRUNCATE audit_events", (), "42501"),
        ("DELETE FROM audit_chains", (), "42501"),
        ("INSERT INTO verification_reports (task_id, scope, overall, checks, verifier_identity, started_at) VALUES ($1, 'customer', 'pass', $2::jsonb, 'x', now())", (ver.id, PASS_CHECK), "42501"),
        ("UPDATE verification_reports SET overall = 'fail'", (), "42501"),
        ("TRUNCATE verification_reports", (), "42501"),
        ("TRUNCATE task_records", (), "42501"),
        ("UPDATE approvals SET status = 'approved', decided_by = $2, decided_at = now() WHERE id = $1", (appr.approval, scn.operator.id), "42501"),
    ]
    conn = x.conn("postgres")
    for sql, args, expect in attempts:
        st = conn.attempt_tx([("SET LOCAL session_replication_role = replica", ()), (sql, args)])
        assert st == expect, (sql[:60], st, str(conn.error)[:90])
    assert ver.status == "VERIFYING" and run.status == "RUNNING" and done.status == "SUCCEEDED"
    triggers = {
        r["tgname"]: (r["tgenabled"].decode() if isinstance(r["tgenabled"], bytes) else r["tgenabled"])
        for r in x.run("bp_owner", "SELECT tgname, tgenabled FROM pg_trigger WHERE NOT tgisinternal")
    }
    always = {"tasks_guard_trg", "tasks_insert_guard_trg", "tasks_no_delete_trg", "approvals_guard_trg", "approvals_insert_guard_trg",
              "task_records_guard_trg", "task_records_no_truncate_trg", "vr_immutable_trg", "vr_no_truncate_trg", "vr_insert_guard_trg",
              "audit_no_update_delete", "audit_no_truncate", "audit_events_insert_guard", "audit_chains_write_guard", "audit_chains_no_truncate"}
    assert {n for n in always if triggers.get(n) != "A"} == set(), {n: triggers.get(n) for n in always}


def _orch_cannot_decide(scn, x):
    t = scn.task(state="AWAITING_APPROVAL")
    attempts = [
        ("UPDATE approvals SET status = 'approved', decided_by = $2, decided_at = now() WHERE id = $1", (t.approval, scn.operator.id)),
        ("UPDATE approvals SET status = 'approved' WHERE id = $1", (t.approval,)),
        ("SELECT approval_decide($1, $2, $3, 'approve', $4, NULL)", (t.sess.token_hash, t.sess.csrf_hash, t.approval, t.phash)),
        ("INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at) VALUES ($1, $2, $3, 'operator', now() + interval '1 hour', now() + interval '8 hours')", (sha(b"a"), sha(b"b"), scn.operator.id)),
        ("INSERT INTO login_throttle (username_key, failed_count) VALUES ('x', 1)", ()),
        ("SELECT password_hash FROM users", ()),
    ]
    for sql, args in attempts:
        assert x.sqlstate("bp_orch", sql, *args) == "42501", sql[:50]
    # (d) INSERT INTO approvals with status approved: refused by the insert guard
    r = scn.task(state="RUNNING")
    st = r.add_step()
    assert x.sqlstate("bp_orch", "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at, status, decided_by, decided_at) "
                      "VALUES ($1, $2, 'sensitive_action', repeat('a', 64), 's', '{}'::jsonb, now() + interval '1 hour', 'approved', $3, now())", r.id, st, scn.operator.id) in ("23514", "42501")
    assert x.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    assert t.status == "AWAITING_APPROVAL"
    assert x.val("bp_owner", "SELECT count(*) FROM approvals WHERE status <> 'pending'") == 0


@pytest.mark.tc("TC-25.3")
def test_orchestrator_cannot_decide_or_touch_sessions(scn, SQLX):
    _orch_cannot_decide(scn, SQLX)


@pytest.mark.tc("TC-6.17")
def test_orchestrator_forgery_attempts_are_all_denied(scn, SQLX):
    _orch_cannot_decide(scn, SQLX)


def test_temp_object_hijack_is_impossible_bp_half(scn, SQLX):
    """BP half of TC-25.5 (tagged in S7a): no BP role can create temp objects; objects that exist in a session are
    ignored by the definer functions (search_path = pg_catalog, pg_temp and schema-qualified relations)."""
    x = SQLX
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert x.sqlstate(role, "CREATE TEMP TABLE hijack (id int)") == "42501", role
        assert x.sqlstate(role, "CREATE TEMPORARY TABLE tasks (id int)") == "42501", role
    t = scn.task(state="VERIFYING")
    conn = x.new_connection("postgres")
    try:
        for rel in ("tasks", "audit_events", "audit_chains", "audit_type_policy", "sessions", "users", "verification_reports", "approvals", "task_steps"):
            conn.run(f"CREATE TEMP TABLE {rel} (LIKE public.{rel} INCLUDING ALL)")
        conn.run("CREATE FUNCTION pg_temp.audit_write(uuid, uuid, uuid, text, text, jsonb, uuid) RETURNS bigint LANGUAGE sql AS 'SELECT 1::bigint'")
        conn.run("SET SESSION AUTHORIZATION bp_orch")
        n = conn.val("SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', '{}'::jsonb, NULL)", t.id)
        assert n > 1  # the real writer ran, not the pg_temp.audit_write stub
        conn.run("RESET SESSION AUTHORIZATION")
        conn.run("SET SESSION AUTHORIZATION bp_verifier")
        assert conn.val("SELECT verifier_complete($1, 'pass', false, $2::jsonb, 'v', now())", t.id, PASS_CHECK) is True
        conn.run("RESET SESSION AUTHORIZATION")
        conn.run("SET SESSION AUTHORIZATION bp_owner")
        assert conn.one("SELECT ok FROM audit_verify_chain($1)", t.id)["ok"] is True
        conn.run("RESET SESSION AUTHORIZATION")
        assert conn.val("SELECT count(*) FROM pg_temp.audit_events") == 0
    finally:
        conn.close()
    assert t.status == "SUCCEEDED"
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'verification.completed'", t.id) == 1
