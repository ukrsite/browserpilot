# ruff: noqa: E501
"""Privilege catalogue and definer-function inspection (DB schema section 4, 1.1, 3.9a).

TC-D.1  every (role, object, privilege) equals the section 4 matrix, no extra and none missing
TC-D.6  bp_verify_definer is exactly as designed
TC-D.8  every SECURITY DEFINER function: pinned search_path, schema-qualified relations, exact EXECUTE grants
TC-25.18 a new table gets no grants for any bp_* role
TC-25.19 DDL (an Alembic-style migration) is not blocked by the guards
"""

from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.db

ROLES = ("bp_api", "bp_orch", "bp_verifier", "bp_verify_definer", "public")
TABLE_PRIVS = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
COL_PRIVS = ("SELECT", "INSERT", "UPDATE", "REFERENCES")

# ---- the section 4 matrix, transcribed as data: {role: {table: {"table": {privs}, "cols": {priv: {columns}}}}}
ORCH_TASK_UPDATE = {
    "status", "failure_reason", "failure_detail", "params", "params_schema_version", "needs_operator_review",
    "needs_review_reason", "created_records", "plan_state", "approval_wait_seconds", "step_count",
    "consecutive_failures", "relogin_used", "finish_outcome", "summary_display", "metrics", "lease_owner",
    "lease_expires_at", "intake_lease_owner", "intake_lease_expires_at", "intake_attempts", "intake_last_error",
    "verification_overdue_at",
}
VERIFIER_TASK_SELECT = {"id", "status", "target_profile", "params", "verify_lease_owner", "verify_lease_expires_at"}

MATRIX: dict[str, dict[str, dict[str, object]]] = {
    "bp_api": {
        **{t: {"table": {"SELECT"}} for t in (
            "tasks", "task_steps", "approvals", "snapshots", "task_records", "verification_reports",
            "browser_profiles", "audit_events", "service_heartbeats", "orchestrator_status", "alembic_version", "users")},
        "sessions": {"table": {"SELECT", "INSERT", "UPDATE", "DELETE"}},
        "login_throttle": {"table": {"SELECT", "INSERT", "UPDATE", "DELETE"}},
    },
    "bp_orch": {
        **{t: {"table": {"SELECT"}} for t in ("tasks", "browser_profiles", "verification_reports", "audit_events")},
        "task_steps": {"table": {"SELECT", "INSERT", "UPDATE"}},
        "approvals": {"table": {"SELECT", "INSERT"}},
        "task_records": {"table": {"SELECT", "INSERT"}},
        "snapshots": {"table": {"SELECT", "INSERT", "DELETE"}},
        "model_calls": {"table": {"SELECT", "INSERT"}},
        "orchestrator_status": {"table": {"SELECT", "INSERT", "UPDATE"}},
    },
    "bp_verifier": {
        "task_records": {"table": {"SELECT"}},
        "service_heartbeats": {"table": {"SELECT", "INSERT"}},
    },
    "bp_verify_definer": {
        "tasks": {"table": {"SELECT"}},
        "verification_reports": {"table": {"SELECT", "INSERT"}},
    },
    "public": {},
}
# column level (privileges of listed columns on top of the table level)
MATRIX["bp_api"]["tasks"]["cols"] = {"UPDATE": {"status"}}
MATRIX["bp_api"]["tasks"]["table"] = {"SELECT", "INSERT"}  # INSERT ON tasks (tasks_insert_guard: fresh PENDING only)
MATRIX["bp_api"]["users"]["cols"] = {"UPDATE": {"last_login_at"}}
MATRIX["bp_orch"]["tasks"]["cols"] = {"UPDATE": ORCH_TASK_UPDATE}
MATRIX["bp_orch"]["approvals"]["cols"] = {"UPDATE": {"consumed_at"}}
MATRIX["bp_orch"]["model_calls"]["cols"] = {"UPDATE": {"request_redacted", "response_redacted", "payloads_purged_at"}}
MATRIX["bp_verifier"]["tasks"] = {"table": set(), "cols": {"SELECT": VERIFIER_TASK_SELECT, "UPDATE": {"verify_lease_owner", "verify_lease_expires_at"}}}
MATRIX["bp_verifier"]["service_heartbeats"]["cols"] = {"UPDATE": {"instance", "beat_at"}}
MATRIX["bp_verify_definer"]["tasks"]["cols"] = {"UPDATE": {"status", "failure_reason", "metrics"}}

# EXECUTE on the non-extension functions of schema public (the owner always has it)
EXECUTE = {
    "audit_write": {"bp_verify_definer"},
    "audit_append": {"bp_api", "bp_orch"},
    "audit_verify_chain": set(),
    "verifier_complete": {"bp_verifier", "bp_verify_definer"},  # the owner holds EXECUTE implicitly
    "approval_decide": {"bp_api"},
    "approval_expire": {"bp_orch"},
    "approval_cancel_pending": {"bp_api", "bp_orch"},
    # tasks_guard runs with invoker rights and calls this helper as the updating role (migration 0003 note)
    "task_transition_allowed": {"bp_api", "bp_orch", "bp_verify_definer"},
}

DEFINER_FUNCTIONS = {
    "audit_write": "bp_owner",
    "audit_append": "bp_owner",
    "audit_verify_chain": "bp_owner",
    "approval_decide": "bp_owner",
    "approval_expire": "bp_owner",
    "approval_cancel_pending": "bp_owner",
    "verifier_complete": "bp_verify_definer",
}


def _tables(db):
    return [
        r["relname"]
        for r in db.run(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 1"
        )
    ]


def _columns(db, table):
    return [
        r["attname"]
        for r in db.run(
            "SELECT attname FROM pg_attribute WHERE attrelid = ('public.' || $1)::regclass "
            "AND attnum > 0 AND NOT attisdropped ORDER BY attnum",
            table,
        )
    ]


@pytest.mark.tc("TC-D.1")
def test_privilege_catalogue_equals_matrix(bp_owner):
    db = bp_owner
    problems: list[str] = []
    tables = _tables(db)
    assert {"tasks", "approvals", "audit_events", "audit_type_policy", "alembic_version"} <= set(tables)
    for role in ROLES:
        spec = MATRIX[role]
        for table in tables:
            exp = spec.get(table, {})
            exp_tbl = set(exp.get("table", set()))  # type: ignore[arg-type]
            exp_cols: dict[str, set[str]] = exp.get("cols", {})  # type: ignore[assignment]
            for priv in TABLE_PRIVS:
                got = db.val("SELECT has_table_privilege($1, ('public.' || $2)::regclass, $3)", role, table, priv)
                if got != (priv in exp_tbl):
                    problems.append(f"{role} {priv} ON {table}: got {got}, expected {priv in exp_tbl}")
            for col in _columns(db, table):
                for priv in COL_PRIVS:
                    want = priv in exp_tbl or col in exp_cols.get(priv, set())
                    got = db.val(
                        "SELECT has_column_privilege($1, ('public.' || $2)::regclass, $3, $4)", role, table, col, priv
                    )
                    if got != want:
                        problems.append(f"{role} {priv}({col}) ON {table}: got {got}, expected {want}")
        # functions of schema public that do not belong to an extension (citext's must stay callable)
        for r in db.run(
            "SELECT p.oid, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')"
        ):
            want = role in EXECUTE.get(r["proname"], set())
            got = db.val("SELECT has_function_privilege($1, $2::oid, 'EXECUTE')", role, r["oid"])
            if got != want:
                problems.append(f"{role} EXECUTE {r['proname']}: got {got}, expected {want}")
        # schema, sequence and database level
        if db.val("SELECT has_schema_privilege($1, 'public', 'CREATE')", role):
            problems.append(f"{role} has CREATE on schema public")
        for priv in ("USAGE", "UPDATE", "SELECT"):
            if db.val("SELECT has_sequence_privilege($1, 'public.audit_events_id_seq', $2)", role, priv):
                problems.append(f"{role} has {priv} on audit_events_id_seq")
        if db.val("SELECT has_database_privilege($1, current_database(), 'TEMPORARY')", role):
            problems.append(f"{role} has TEMPORARY on the database")
        connect = db.val("SELECT has_database_privilege($1, current_database(), 'CONNECT')", role)
        if connect != (role in ("bp_api", "bp_orch", "bp_verifier")):
            problems.append(f"{role} CONNECT: got {connect}")
    assert not problems, "\n".join(problems)


@pytest.mark.tc("TC-D.6")
def test_verify_definer_is_exactly_as_designed(bp_owner):
    db = bp_owner
    role = db.one(
        "SELECT rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
        "FROM pg_roles WHERE rolname = 'bp_verify_definer'"
    )
    assert role is not None and not any(role.values()), "bp_verify_definer must be NOLOGIN with no attribute"
    owned = [r["proname"] for r in db.run("SELECT proname FROM pg_proc WHERE pg_get_userbyid(proowner) = 'bp_verify_definer'")]
    assert owned == ["verifier_complete"]
    other_objects = db.val(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND pg_get_userbyid(c.relowner) = 'bp_verify_definer'"
    )
    assert other_objects == 0
    upd = {
        r["attname"]
        for r in db.run(
            "SELECT attname FROM pg_attribute WHERE attrelid = 'public.tasks'::regclass AND attnum > 0 AND NOT attisdropped "
            "AND has_column_privilege('bp_verify_definer', 'public.tasks', attname, 'UPDATE')"
        )
    }
    assert upd == {"status", "failure_reason", "metrics"}
    assert db.val("SELECT has_table_privilege('bp_verify_definer', 'public.tasks', 'SELECT')")
    assert not db.val("SELECT has_table_privilege('bp_verify_definer', 'public.tasks', 'INSERT')")
    assert db.val("SELECT has_table_privilege('bp_verify_definer', 'public.verification_reports', 'SELECT')")
    assert db.val("SELECT has_table_privilege('bp_verify_definer', 'public.verification_reports', 'INSERT')")
    assert not db.val("SELECT has_table_privilege('bp_verify_definer', 'public.verification_reports', 'UPDATE')")
    sig = "(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid)"
    assert db.val(f"SELECT has_function_privilege('bp_verify_definer', 'audit_write{sig}', 'EXECUTE')")
    assert not db.val(f"SELECT has_function_privilege('bp_verify_definer', 'audit_append{sig}', 'EXECUTE')")
    # nobody can become the definer: bp_owner holds no SET right on it
    assert not db.val("SELECT pg_has_role('bp_owner', 'bp_verify_definer', 'SET')")
    assert db.sqlstate("SET ROLE bp_verify_definer") == "42501"


@pytest.mark.tc("TC-D.8")
def test_definer_function_catalogue(bp_owner):
    db = bp_owner
    rows = db.run(
        "SELECT p.proname, pg_get_userbyid(p.proowner) AS owner, p.proconfig, p.prosrc, p.oid FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.prosecdef ORDER BY 1"
    )
    assert {r["proname"] for r in rows} == set(DEFINER_FUNCTIONS)
    relations = _tables(db)
    for r in rows:
        name = r["proname"]
        assert "search_path=pg_catalog, pg_temp" in (r["proconfig"] or []), f"{name}: search_path not pinned"
        assert r["owner"] == DEFINER_FUNCTIONS[name], f"{name}: owner {r['owner']}"
        body = re.sub(r"--[^\n]*", "", re.sub(r"'(?:[^']|'')*'", "''", r["prosrc"]))  # drop literals, comments
        for rel in relations:
            m = re.search(rf"(?<![\w.]){rel}(?!\w)", body)
            assert m is None, f"{name}: unqualified relation {rel!r} near {body[max(0, m.start() - 30): m.end() + 10]!r}"  # type: ignore[union-attr]
        grantees = {
            g
            for g in ("bp_api", "bp_orch", "bp_verifier", "bp_verify_definer", "public")
            if db.val("SELECT has_function_privilege($1, $2::oid, 'EXECUTE')", g, r["oid"])
        }
        assert grantees == EXECUTE[name], f"{name}: EXECUTE {sorted(grantees)} != {sorted(EXECUTE[name])}"
    # the invoker-rights guards that touch other relations also pin the path
    for r in db.run(
        "SELECT proname, proconfig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND NOT prosecdef AND proname IN ('tasks_guard','tasks_insert_guard','approvals_guard',"
        "'approvals_insert_guard','task_records_guard','tasks_notify','approvals_notify')"
    ):
        assert "search_path=pg_catalog, pg_temp" in (r["proconfig"] or []), r["proname"]


@pytest.mark.tc("TC-25.18")
def test_new_table_has_no_default_grants(bp_owner, SQLX):
    bp_owner.run("CREATE TABLE s2_probe_table (id int PRIMARY KEY, v text)")
    bp_owner.run("INSERT INTO s2_probe_table VALUES (1, 'x')")
    try:
        for role in ("bp_api", "bp_orch", "bp_verifier"):
            for stmt in (
                "SELECT * FROM s2_probe_table",
                "INSERT INTO s2_probe_table VALUES (2, 'y')",
                "UPDATE s2_probe_table SET v = 'z'",
                "DELETE FROM s2_probe_table",
            ):
                assert SQLX.sqlstate(role, stmt) == "42501", (role, stmt)
            assert not bp_owner.val("SELECT has_table_privilege($1, 'public.s2_probe_table', 'SELECT')", role)
        assert SQLX.sqlstate("bp_api", "CREATE TABLE s2_forbidden (id int)") == "42501"
    finally:
        bp_owner.run("DROP TABLE s2_probe_table")


@pytest.mark.tc("TC-25.19")
def test_ddl_is_not_blocked_by_guards(scn, bp_owner):
    t = scn.task(state="SUCCEEDED")  # a populated database with a terminal task and an audit chain
    bp_owner.run("ALTER TABLE tasks ADD COLUMN s2_probe_col text")
    bp_owner.run("CREATE INDEX s2_probe_idx ON tasks (s2_probe_col)")
    bp_owner.run("ALTER TABLE tasks DROP COLUMN s2_probe_col")
    bp_owner.run("ALTER TABLE audit_events ADD COLUMN s2_probe_col text")  # DDL on evidence tables works
    bp_owner.run("ALTER TABLE audit_events DROP COLUMN s2_probe_col")
    assert t.status == "SUCCEEDED"
    assert bp_owner.attempt("UPDATE tasks SET status = 'RUNNING' WHERE id = $1", t.id) == "23514"  # only DML shapes
