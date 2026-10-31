# ruff: noqa: E501
"""Slice 1 database smoke checks against a REAL PostgreSQL 16 (guards, roles, audit chain, definer functions).

Starts a throwaway `postgres:16-alpine` container through the docker CLI, runs infra/postgres/init/01-roles.sh
at volume creation, then `alembic upgrade head` as bp_owner, and talks to it as each login role over asyncpg.
Skipped when docker is unavailable. Not tagged with TC ids (S1 owns 0 TCs); S2 owns the full DB suite.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import UTC
from pathlib import Path

import asyncpg
import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

pytestmark = pytest.mark.db

ROOT = Path(__file__).resolve().parents[2]
PW = {"bp_owner": "ow-pw", "bp_api": "api-pw", "bp_orch": "orch-pw", "bp_verifier": "ver-pw"}
DB = "browserpilot"
IMAGE = "postgres:16-alpine"


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


@pytest.fixture(scope="module")
def pg_port():
    if shutil.which("docker") is None or _docker("info", check=False).returncode != 0:
        pytest.skip("docker is not available")
    name = f"bp-s1-db-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    _docker(
        "run",
        "-d",
        "--rm",
        "--name",
        name,
        "-e",
        "POSTGRES_PASSWORD=bootstrap-pw",
        "-e",
        f"POSTGRES_DB={DB}",
        "-e",
        f"POSTGRES_BP_OWNER_PASSWORD={PW['bp_owner']}",
        "-e",
        f"POSTGRES_BP_API_PASSWORD={PW['bp_api']}",
        "-e",
        f"POSTGRES_BP_ORCH_PASSWORD={PW['bp_orch']}",
        "-e",
        f"POSTGRES_BP_VERIFIER_PASSWORD={PW['bp_verifier']}",
        "-v",
        f"{ROOT / 'infra/postgres/init'}:/docker-entrypoint-initdb.d:ro",
        "-p",
        "127.0.0.1::5432",
        IMAGE,
    )
    try:
        port = int(_docker("port", name, "5432/tcp").stdout.split(":")[-1])
        deadline = time.time() + 60
        while True:
            try:
                asyncio.run(_ping(port))
                break
            except Exception:
                if time.time() > deadline:
                    raise
                time.sleep(1)
        env = {
            **os.environ,
            "BP_MIGRATE_DATABASE_URL": f"postgresql+asyncpg://bp_owner:{PW['bp_owner']}@127.0.0.1:{port}/{DB}",
        }
        subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(ROOT / "backend/alembic.ini"),
                "upgrade",
                "head",
            ],
            check=True,
            env=env,
            cwd=ROOT / "backend",
        )
        yield port
    finally:
        _docker("rm", "-f", name, check=False)


async def _ping(port: int) -> None:
    # the init scripts restart the server once; "bp_owner can log in" means init has finished
    c = await asyncpg.connect(
        host="127.0.0.1", port=port, user="bp_owner", password=PW["bp_owner"], database=DB
    )
    await c.close()


class Db:
    def __init__(self, port: int) -> None:
        self.port = port

    def run(self, role: str, sql: str, *args, one: bool = False):
        async def go():
            c = await asyncpg.connect(
                host="127.0.0.1", port=self.port, user=role, password=PW[role], database=DB
            )
            try:
                rows = await c.fetch(sql, *args)
                return (rows[0] if rows else None) if one else rows
            finally:
                await c.close()

        return asyncio.run(go())

    def sqlstate(self, role: str, sql: str, *args) -> str | None:
        try:
            self.run(role, sql, *args)
        except asyncpg.PostgresError as e:
            return e.sqlstate
        return None


@pytest.fixture(scope="module")
def db(pg_port):
    return Db(pg_port)


LIMITS = json.dumps(
    {
        "max_steps": 40,
        "max_wall_clock_seconds": 600,
        "max_consecutive_failures": 3,
        "approval_timeout_seconds": 1800,
    }
)
PARAMS = json.dumps(
    {"scope": "customer", "customer": {"name": "Beta Heating", "name_normalized": "beta heating"}}
)


class Scenario:
    """A task driven through the real roles, one active task per (fresh) profile."""

    def __init__(self, db: Db, role: str = "operator") -> None:
        self.db = db
        self.profile = f"prof_{uuid.uuid4().hex[:10]}"
        self.token = os.urandom(32)
        self.csrf = os.urandom(32)
        db.run(
            "bp_owner",
            """INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path,
              default_currency, credential_ref_names, config, config_sha256)
              VALUES ($1,'p','http://mock-app:8081','{/app/}','/app/login','USD','{a,b}','{}'::jsonb,$2)""",
            self.profile,
            "0" * 64,
        )
        self.user = db.run(
            "bp_owner",
            """INSERT INTO users (username, password_hash, role)
              VALUES ($1,'x-argon2id-placeholder-hash',$2::user_role) RETURNING id""",
            f"user_{uuid.uuid4().hex[:8]}",
            role,
            one=True,
        )["id"]
        db.run(
            "bp_api",
            """INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at)
              VALUES ($1,$2,$3,$4::user_role, now() + interval '30 min', now() + interval '8 hours')""",
            hashlib.sha256(self.token).digest(),
            hashlib.sha256(self.csrf).digest(),
            self.user,
            role,
        )
        self.task = db.run(
            "bp_api",
            """INSERT INTO tasks (instruction, target_profile, limits, created_by)
              VALUES ('create customer Beta Heating',$1,$2::jsonb,$3) RETURNING id""",
            self.profile,
            LIMITS,
            self.user,
            one=True,
        )["id"]

    def audit_created(self) -> None:
        self.db.run(
            "bp_api",
            """SELECT audit_append($1,$1,NULL,'user','task.created',
              '{"target_profile":"x"}'::jsonb,$2)""",
            self.task,
            self.user,
        )

    def to_running(self) -> None:
        self.db.run(
            "bp_orch",
            "UPDATE tasks SET params=$2::jsonb, params_schema_version='1' WHERE id=$1",
            self.task,
            PARAMS,
        )
        self.db.run(
            "bp_orch",
            """UPDATE tasks SET status='RUNNING', lease_owner='orch-1',
              lease_expires_at = now() + interval '30 seconds' WHERE id=$1""",
            self.task,
        )

    def add_step(self) -> uuid.UUID:
        return self.db.run(
            "bp_orch",
            """INSERT INTO task_steps (task_id, seq, action_type, action_schema_version,
              proposed_action, validation_result, policy_class)
              VALUES ($1,1,'click','1','{}'::jsonb,'valid','sensitive') RETURNING id""",
            self.task,
            one=True,
        )["id"]

    def to_awaiting(self) -> tuple[uuid.UUID, uuid.UUID, str]:
        step = self.add_step()
        h = "a" * 64
        appr = self.db.run(
            "bp_orch",
            """INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at)
              VALUES ($1,$2,'sensitive_action',$3,'create customer','{}'::jsonb, now() + interval '30 min') RETURNING id""",
            self.task,
            step,
            h,
            one=True,
        )["id"]
        self.db.run("bp_orch", "UPDATE tasks SET status='AWAITING_APPROVAL' WHERE id=$1", self.task)
        return step, appr, h

    def decide(self, appr, h, decision="approve", token=None, csrf=None, role="bp_api") -> str:
        r = self.db.run(
            role,
            "SELECT approval_decide($1,$2,$3,$4,$5,NULL) AS r",
            hashlib.sha256(token or self.token).digest(),
            hashlib.sha256(csrf or self.csrf).digest(),
            appr,
            decision,
            h,
            one=True,
        )
        return r["r"]

    def to_verifying(self) -> None:
        self.to_running()
        self.db.run(
            "bp_orch",
            "UPDATE tasks SET status='VERIFYING', finish_outcome='completed' WHERE id=$1",
            self.task,
        )

    def row(self):
        return self.db.run("bp_owner", "SELECT * FROM tasks WHERE id=$1", self.task, one=True)


PASS_CHECKS = json.dumps([{"record": "customer", "check": "exists_unique", "status": "pass"}])


def test_roles_are_superuser_free_and_definer_nologin(db):
    rows = db.run(
        "bp_owner",
        "SELECT rolname, rolsuper, rolcanlogin FROM pg_roles WHERE rolname LIKE 'bp\\_%' ORDER BY 1",
    )
    got = {r["rolname"]: (r["rolsuper"], r["rolcanlogin"]) for r in rows}
    assert got == {
        "bp_api": (False, True),
        "bp_orch": (False, True),
        "bp_owner": (False, True),
        "bp_verifier": (False, True),
        "bp_verify_definer": (False, False),
    }
    # the SET right used for ALTER FUNCTION OWNER was revoked again by 0002: bp_owner cannot act as the definer
    assert (
        db.run(
            "bp_owner", "SELECT pg_has_role('bp_owner','bp_verify_definer','SET') AS m", one=True
        )["m"]
        is False
    )
    assert db.sqlstate("bp_owner", "SET ROLE bp_verify_definer") == "42501"
    owner = db.run(
        "bp_owner",
        "SELECT pg_get_userbyid(proowner) AS o FROM pg_proc WHERE proname='verifier_complete'",
        one=True,
    )
    assert owner["o"] == "bp_verify_definer"


def test_definer_functions_pin_search_path(db):
    rows = db.run(
        "bp_owner",
        """SELECT proname, proconfig FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND prosecdef""",
    )
    assert {r["proname"] for r in rows} >= {
        "audit_write",
        "audit_append",
        "audit_verify_chain",
        "verifier_complete",
        "approval_decide",
        "approval_expire",
        "approval_cancel_pending",
    }
    for r in rows:
        assert "search_path=pg_catalog, pg_temp" in (r["proconfig"] or []), r["proname"]


def test_direct_insert_of_non_fresh_task_fails_for_every_role(db):
    s = Scenario(db)
    for role, uid in (("bp_api", s.user), ("bp_owner", s.user)):
        state = db.sqlstate(
            role,
            """INSERT INTO tasks (instruction, target_profile, limits, created_by, status,
              finish_outcome, verifying_started_at, finished_at)
              VALUES ('x',$1,$2::jsonb,$3,'SUCCEEDED','completed', now(), now())""",
            s.profile,
            LIMITS,
            uid,
        )
        assert state == "23514", role  # tasks_insert_guard (check_violation)
    # bp_orch has no INSERT privilege at all
    assert (
        db.sqlstate(
            "bp_orch",
            "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('x',$1,$2::jsonb,$3)",
            s.profile,
            LIMITS,
            s.user,
        )
        == "42501"
    )


def test_orch_cannot_approve_and_forged_inserts_fail(db):
    s = Scenario(db)
    s.to_running()
    step, appr, h = s.to_awaiting()
    assert (
        db.sqlstate("bp_orch", "UPDATE approvals SET status='approved' WHERE id=$1", appr)
        == "42501"
    )
    assert (
        db.sqlstate("bp_api", "UPDATE approvals SET status='approved' WHERE id=$1", appr) == "42501"
    )
    assert (
        db.sqlstate("bp_orch", "UPDATE approvals SET decided_by=$2 WHERE id=$1", appr, s.user)
        == "42501"
    )
    # approval_decide is not executable by bp_orch
    assert (
        db.sqlstate(
            "bp_orch",
            "SELECT approval_decide($1,$2,$3,'approve',$4,NULL)",
            hashlib.sha256(s.token).digest(),
            hashlib.sha256(s.csrf).digest(),
            appr,
            h,
        )
        == "42501"
    )
    # bp_orch cannot fake a rejection or a move back to RUNNING either (tasks_guard)
    assert (
        db.sqlstate("bp_orch", "UPDATE tasks SET status='RUNNING' WHERE id=$1", s.task) == "42501"
    )
    assert (
        db.sqlstate(
            "bp_orch",
            "UPDATE tasks SET status='FAILED', failure_reason='APPROVAL_REJECTED' WHERE id=$1",
            s.task,
        )
        == "42501"
    )
    # approvals insert guard: born pending only, only for a RUNNING task
    s2 = Scenario(db)
    s2.to_running()
    st2 = s2.add_step()
    assert (
        db.sqlstate(
            "bp_orch",
            """INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload,
          expires_at, status, decided_by, decided_at) VALUES ($1,$2,'sensitive_action',$3,'s','{}'::jsonb,
          now() + interval '1 hour','approved',$4,now())""",
            s2.task,
            st2,
            "b" * 64,
            s2.user,
        )
        == "23514"
    )  # approvals_insert_guard
    assert (
        db.sqlstate(
            "bp_owner",
            """INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload,
          expires_at, status, decided_by, decided_at) VALUES ($1,$2,'sensitive_action',$3,'s','{}'::jsonb,
          now() + interval '1 hour','approved',$4,now())""",
            s2.task,
            st2,
            "b" * 64,
            s2.user,
        )
        == "23514"
    )
    # tasks cannot be deleted or truncated
    assert db.sqlstate("bp_owner", "DELETE FROM tasks WHERE id=$1", s.task) == "42501"


def test_approval_decide_needs_live_operator_session(db):
    s = Scenario(db)
    s.to_running()
    _step, appr, h = s.to_awaiting()
    assert s.decide(appr, h, token=os.urandom(32)) == "unauthenticated"
    assert s.decide(appr, "c" * 64) == "hash_mismatch"
    assert s.row()["status"] == "AWAITING_APPROVAL"
    assert s.decide(appr, h) == "approved"
    t = s.row()
    assert t["status"] == "RUNNING" and t["approval_wait_seconds"] >= 0
    assert s.decide(appr, h) == "already_decided"
    ap = db.run("bp_owner", "SELECT status, decided_by FROM approvals WHERE id=$1", appr, one=True)
    assert ap["status"] == "approved" and ap["decided_by"] == s.user
    # consume as the orchestrator, only while RUNNING; a second consume matches nothing
    got = db.run(
        "bp_orch",
        "UPDATE approvals SET consumed_at=now() WHERE id=$1 AND status='approved' AND consumed_at IS NULL RETURNING id",
        appr,
    )
    assert len(got) == 1
    # an auditor session is refused
    a = Scenario(db, role="auditor")
    a.to_running()
    _st, appr2, h2 = a.to_awaiting()
    assert a.decide(appr2, h2) == "forbidden"
    # reject path ends FAILED/APPROVAL_REJECTED
    r = Scenario(db)
    r.to_running()
    _st, appr3, h3 = r.to_awaiting()
    assert r.decide(appr3, h3, decision="reject") == "rejected"
    t = r.row()
    assert (t["status"], t["failure_reason"]) == ("FAILED", "APPROVAL_REJECTED") and t[
        "finished_at"
    ] is not None


def test_tasks_guard_stamps_timestamps(db):
    s = Scenario(db)
    t0 = s.row()
    assert (
        t0["started_at"] is None
        and t0["finished_at"] is None
        and t0["verifying_started_at"] is None
    )
    s.to_running()
    t1 = s.row()
    assert t1["started_at"] is not None and t1["verifying_started_at"] is None
    db.run(
        "bp_orch",
        "UPDATE tasks SET status='VERIFYING', finish_outcome='completed' WHERE id=$1",
        s.task,
    )
    t2 = s.row()
    assert t2["verifying_started_at"] is not None and t2["finished_at"] is None
    # a caller cannot set the stamped columns (no column privilege) nor via owner outside the transition
    assert (
        db.sqlstate("bp_orch", "UPDATE tasks SET verifying_started_at=now() WHERE id=$1", s.task)
        == "42501"
    )
    assert (
        db.sqlstate(
            "bp_owner",
            "UPDATE tasks SET verifying_started_at=now() - interval '1 day' WHERE id=$1",
            s.task,
        )
        == "23514"
    )
    # terminal: api cancels, finished_at stamped by the guard
    assert db.run("bp_api", "UPDATE tasks SET status='CANCELLED' WHERE id=$1 RETURNING id", s.task)
    t3 = s.row()
    assert t3["status"] == "CANCELLED" and t3["finished_at"] is not None
    # terminal rows are immutable
    assert (
        db.sqlstate("bp_orch", "UPDATE tasks SET status='RUNNING' WHERE id=$1", s.task) is not None
    )
    # bp_api may only cancel
    s2 = Scenario(db)
    assert (
        db.sqlstate("bp_api", "UPDATE tasks SET status='RUNNING' WHERE id=$1", s2.task) == "42501"
    )
    # bp_orch may never cancel
    assert (
        db.sqlstate("bp_orch", "UPDATE tasks SET status='CANCELLED' WHERE id=$1", s2.task)
        == "42501"
    )


def test_one_active_task_per_profile(db):
    s = Scenario(db)
    s.to_running()
    other = db.run(
        "bp_api",
        """INSERT INTO tasks (instruction, target_profile, limits, created_by)
          VALUES ('second',$1,$2::jsonb,$3) RETURNING id""",
        s.profile,
        LIMITS,
        s.user,
        one=True,
    )["id"]
    db.run("bp_orch", "UPDATE tasks SET params=$2::jsonb WHERE id=$1", other, PARAMS)
    assert db.sqlstate("bp_orch", "UPDATE tasks SET status='RUNNING' WHERE id=$1", other) == "23505"


def test_verifier_complete_is_the_only_path_to_succeeded(db):
    s = Scenario(db)
    s.audit_created()
    s.to_verifying()
    # nobody can write the outcome directly
    for role in ("bp_owner", "bp_orch", "bp_api"):
        sql = "UPDATE tasks SET status='SUCCEEDED' WHERE id=$1"
        assert db.sqlstate(role, sql, s.task) in ("42501",), role
    assert (
        db.sqlstate("bp_verifier", "UPDATE tasks SET status='SUCCEEDED' WHERE id=$1", s.task)
        == "42501"
    )
    # no direct report insert, no direct audit write, no verifier_complete for orch/api
    assert (
        db.sqlstate(
            "bp_orch",
            """INSERT INTO verification_reports (task_id, scope, overall, checks, verifier_identity, started_at)
          VALUES ($1,'customer','pass',$2::jsonb,'x',now())""",
            s.task,
            PASS_CHECKS,
        )
        == "42501"
    )
    for role in ("bp_orch", "bp_api"):
        assert (
            db.sqlstate(
                role,
                "SELECT verifier_complete($1,'pass',false,$2::jsonb,'v',now())",
                s.task,
                PASS_CHECKS,
            )
            == "42501"
        )
    assert (
        db.sqlstate(
            "bp_verifier",
            "SELECT audit_write($1,$1,NULL,'verifier','verification.completed','{}'::jsonb,NULL)",
            s.task,
        )
        == "42501"
    )
    assert (
        db.sqlstate(
            "bp_verifier",
            "SELECT audit_append($1,$1,NULL,'verifier','verification.completed','{}'::jsonb,NULL)",
            s.task,
        )
        == "42501"
    )
    # a pass without the required check set is refused
    assert (
        db.sqlstate(
            "bp_verifier",
            'SELECT verifier_complete($1,\'pass\',false,\'[{"record":"job","status":"pass"}]\'::jsonb,\'v\',now())',
            s.task,
        )
        == "23514"
    )
    assert s.row()["status"] == "VERIFYING"
    # the verifier's own column grant excludes sensitive columns
    assert (
        db.sqlstate("bp_verifier", "SELECT instruction FROM tasks WHERE id=$1", s.task) == "42501"
    )
    assert db.sqlstate("bp_verifier", "SELECT * FROM audit_events") == "42501"
    # the definer path works
    ok = db.run(
        "bp_verifier",
        "SELECT verifier_complete($1,'pass',false,$2::jsonb,'verifier-1',now()) AS r",
        s.task,
        PASS_CHECKS,
        one=True,
    )
    assert ok["r"] is True
    t = s.row()
    assert (
        t["status"] == "SUCCEEDED" and t["finished_at"] is not None and t["failure_reason"] is None
    )
    rep = db.run("bp_owner", "SELECT overall FROM verification_reports WHERE task_id=$1", s.task)
    assert [r["overall"] for r in rep] == ["pass"]
    # reports and audit rows are immutable, a second completion is a no-op
    assert (
        db.sqlstate(
            "bp_owner", "UPDATE verification_reports SET overall='fail' WHERE task_id=$1", s.task
        )
        is not None
    )
    assert (
        db.run(
            "bp_verifier",
            "SELECT verifier_complete($1,'pass',false,$2::jsonb,'v',now()) AS r",
            s.task,
            PASS_CHECKS,
            one=True,
        )["r"]
        is False
    )
    # and the chain written by the definer function verifies
    v = db.run("bp_owner", "SELECT * FROM audit_verify_chain($1)", s.task, one=True)
    assert v["ok"] is True and v["events"] >= 3


def test_verification_failure_path(db):
    s = Scenario(db)
    s.to_verifying()
    fail = json.dumps([{"record": "customer", "check": "exists_unique", "status": "fail"}])
    assert (
        db.run(
            "bp_verifier",
            "SELECT verifier_complete($1,'fail',false,$2::jsonb,'v',now()) AS r",
            s.task,
            fail,
            one=True,
        )["r"]
        is True
    )
    t = s.row()
    assert (t["status"], t["failure_reason"]) == ("FAILED", "VERIFICATION_FAILED")


def test_audit_chain_and_allowlist(db):
    s = Scenario(db)
    s.audit_created()
    s.to_running()
    _step, appr, h = s.to_awaiting()
    db.run(
        "bp_orch",
        """SELECT audit_append($1,$1,NULL,'system','approval.requested','{"approval_id":"x"}'::jsonb,NULL)""",
        s.task,
    )
    assert s.decide(appr, h) == "approved"
    v = db.run("bp_owner", "SELECT * FROM audit_verify_chain($1)", s.task, one=True)
    assert v["ok"] is True and v["events"] == 4  # created, requested, decided, state_changed
    types = [
        r["event_type"]
        for r in db.run(
            "bp_api", "SELECT event_type FROM audit_events WHERE task_id=$1 ORDER BY seq", s.task
        )
    ]
    assert types == ["task.created", "approval.requested", "approval.decided", "task.state_changed"]
    decided = db.run(
        "bp_owner",
        "SELECT actor_user_id FROM audit_events WHERE task_id=$1 AND event_type='approval.decided'",
        s.task,
        one=True,
    )
    assert decided["actor_user_id"] == s.user
    # allowlist: forged operator decisions and cross-role types are refused, and the chain stays valid
    denied = [
        ("bp_orch", "'system','approval.decided'"),
        ("bp_api", "'user','approval.decided'"),
        ("bp_orch", "'verifier','verification.completed'"),
        ("bp_api", "'system','approval.expired'"),
        ("bp_orch", "'user','task.created'"),
        ("bp_orch", "'user','auth.login_succeeded'"),
        ("bp_api", "'agent','model.called'"),
        ("bp_api", "'system','action.dispatched'"),
    ]
    for role, spec in denied:
        assert (
            db.sqlstate(role, f"SELECT audit_append($1,$1,NULL,{spec},'{{}}'::jsonb,NULL)", s.task)
            == "42501"
        ), (role, spec)
    assert (
        db.sqlstate(
            "bp_orch",
            "SELECT audit_append($1,$1,NULL,'system','task.params_extracted','{}'::jsonb,$2)",
            s.task,
            s.user,
        )
        == "42501"
    )
    other = Scenario(db)
    assert (
        db.sqlstate(
            "bp_api",
            "SELECT audit_append($1,$1,NULL,'user','task.created','{}'::jsonb,$2)",
            other.task,
            uuid.uuid4(),
        )
        == "42501"
    )
    for role in ("bp_api", "bp_orch"):
        assert (
            db.sqlstate(
                role,
                "SELECT audit_write($1,$1,NULL,'system','task.created','{}'::jsonb,NULL)",
                s.task,
            )
            == "42501"
        )
        assert db.sqlstate(role, "SELECT * FROM audit_type_policy") == "42501"
        assert db.sqlstate(role, "SELECT * FROM audit_verify_chain($1)", s.task) == "42501"
        for stmt in (
            "UPDATE audit_events SET payload='{}'::jsonb",
            "DELETE FROM audit_events",
            "TRUNCATE audit_events",
            "INSERT INTO audit_events (chain_id, seq, actor, event_type, payload, prev_hash, hash, created_at) "
            "VALUES (gen_random_uuid(),1,'system','task.created','{}'::jsonb,'\\x00'::bytea,'\\x00'::bytea,now())",
        ):
            assert db.sqlstate(role, stmt) == "42501", (role, stmt)
    # even the owner is bound by the append-only triggers
    assert (
        db.sqlstate(
            "bp_owner", "UPDATE audit_events SET payload='{}'::jsonb WHERE task_id=$1", s.task
        )
        == "42501"
    )
    assert db.sqlstate("bp_owner", "TRUNCATE audit_events") == "42501"
    assert (
        db.run("bp_owner", "SELECT ok FROM audit_verify_chain($1)", s.task, one=True)["ok"] is True
    )
    # system chain event written by the orchestrator, verified by chain id
    sysc = "00000000-0000-0000-0000-000000000001"
    db.run(
        "bp_orch",
        "SELECT audit_append($1::uuid,NULL,NULL,'system','snapshot.purged','{\"snapshots_deleted\":0}'::jsonb,NULL)",
        sysc,
    )
    assert (
        db.run("bp_owner", "SELECT ok FROM audit_verify_chain($1::uuid)", sysc, one=True)["ok"]
        is True
    )


def test_temp_objects_revoked_and_no_cross_reads(db):
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert db.sqlstate(role, "CREATE TEMP TABLE x (a int)") == "42501", role
    assert db.sqlstate("bp_orch", "SELECT * FROM users") == "42501"
    assert db.sqlstate("bp_orch", "SELECT * FROM sessions") == "42501"
    assert db.sqlstate("bp_api", "UPDATE service_heartbeats SET beat_at=now()") == "42501"
    assert (
        db.sqlstate(
            "bp_orch", "INSERT INTO service_heartbeats (service, instance) VALUES ('verifier','x')"
        )
        == "42501"
    )
    assert (
        db.sqlstate("bp_api", "INSERT INTO orchestrator_status (instance) VALUES ('x')") == "42501"
    )
    assert db.run(
        "bp_verifier",
        "INSERT INTO service_heartbeats (service, instance) VALUES ('verifier','v1') ON CONFLICT (service) DO UPDATE SET beat_at=now() RETURNING service",
    )
    # head is 0004 (reserved empty index migration, DB 8.1): match the shape, not the exact revision,
    # so adding a later index migration never breaks this S1 smoke
    assert re.fullmatch(
        r"000\d", db.run("bp_api", "SELECT version_num FROM alembic_version")[0]["version_num"]
    )


def test_records_frozen_and_insert_only(db):
    s = Scenario(db)
    s.to_running()
    step = s.add_step()
    rid = str(uuid.uuid4().int % 10**12)
    db.run(
        "bp_orch",
        """INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at)
          VALUES ($1,$2,'customer',$3, now())""",
        s.task,
        step,
        rid,
    )
    assert db.sqlstate("bp_orch", "UPDATE task_records SET record_id='1'") == "42501"
    assert db.sqlstate("bp_orch", "DELETE FROM task_records") == "42501"
    assert (
        db.sqlstate("bp_owner", "UPDATE task_records SET record_id='1'") == "42501"
    )  # guard: insert-only
    db.run(
        "bp_orch",
        "UPDATE tasks SET status='VERIFYING', finish_outcome='completed' WHERE id=$1",
        s.task,
    )
    assert (
        db.sqlstate(
            "bp_orch",
            'UPDATE tasks SET created_records=\'[{"kind":"customer"}]\'::jsonb WHERE id=$1',
            s.task,
        )
        == "23514"
    )


# ---------------------------------------------------------------------------------------------------------------
# Python repository layer + bp-admin CLI against the same database
# ---------------------------------------------------------------------------------------------------------------


def _url(role: str, port: int) -> str:
    return f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{port}/{DB}"


def test_repositories_queue_and_admin_cli(pg_port):
    from datetime import datetime

    from browserpilot.admin import cli
    from browserpilot.db import audit, queue
    from browserpilot.db.engine import current_role, make_engine
    from browserpilot.db.repos import (
        approvals,
        model_calls,
        sessions,
        steps,
        task_records,
        tasks,
        users,
        verification,
    )
    from browserpilot.db.repos import audit as audit_repo

    os.environ["BP_MIGRATE_DATABASE_URL"] = _url("bp_owner", pg_port)
    profile = f"prof_{uuid.uuid4().hex[:10]}"
    token, csrf = os.urandom(32), os.urandom(32)

    async def scenario() -> None:
        api, orch, ver, owner = (
            make_engine(_url(r, pg_port), pool_size=2)
            for r in ("bp_api", "bp_orch", "bp_verifier", "bp_owner")
        )
        try:
            async with api.connect() as c:
                assert await current_role(c) == "bp_api"
            async with owner.begin() as c:
                await c.execute(
                    sa.text(
                        "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path, default_currency, "
                        "credential_ref_names, config, config_sha256) VALUES (:p,'p','http://mock-app:8081','{/app/}','/app/login','USD','{a}','{}'::jsonb,:h)"
                    ),
                    {"p": profile, "h": "0" * 64},
                )
            uid = await cli.create_user(
                f"op_{uuid.uuid4().hex[:6]}", "operator", "correct horse battery staple"
            )
            async with api.begin() as c:
                u = await users.get_by_id(c, uid)
                assert u["password_hash"].startswith("$argon2id$")
                await sessions.create(
                    c,
                    token_hash=hashlib.sha256(token).digest(),
                    csrf_hash=hashlib.sha256(csrf).digest(),
                    user_id=uid,
                    role="operator",
                    idle_minutes=30,
                    absolute_hours=8,
                )
                live = await sessions.find_live(c, hashlib.sha256(token).digest())
                assert live and live["user_role"] == "operator"
                assert (
                    await sessions.throttle_record_failure(
                        c, "ghost", max_failures=2, lock_minutes=15
                    )
                    is None
                )
                assert (
                    await sessions.throttle_record_failure(
                        c, "ghost", max_failures=2, lock_minutes=15
                    )
                    is not None
                )
                assert await sessions.throttle_is_locked(c, "ghost")
                tid = await tasks.insert_task(
                    c,
                    instruction="create customer Beta Heating",
                    target_profile=profile,
                    limits=json.loads(LIMITS),
                    created_by=uid,
                )
                await audit.append(
                    c,
                    task_id=tid,
                    actor="user",
                    event_type="task.created",
                    payload={"target_profile": profile},
                    actor_user_id=uid,
                )
            async with api.connect() as c:
                assert await tasks.queue_position(c, tid) == 1

            instance = "orch-test"
            # the module-scoped database holds active tasks of earlier tests, and intake/verifier claims are global FIFO
            async with owner.begin() as c:
                await c.execute(
                    sa.text(
                        "UPDATE tasks SET status='CANCELLED' WHERE status IN ('PENDING','VERIFYING') AND id <> :t"
                    ).bindparams(sa.bindparam("t", type_=pg.UUID(as_uuid=True))),
                    {"t": tid},
                )
            # intake -> fenced params write -> scheduler head -> claim
            async with orch.begin() as c:
                got = await queue.claim_intake(c, instance)
                assert got == tid
                assert await queue.write_params_fenced(c, tid, instance, json.loads(PARAMS), "1")
                assert not await queue.write_params_fenced(
                    c, tid, instance, json.loads(PARAMS), "1"
                )  # fence consumed
            async with orch.begin() as c:
                head = await queue.fifo_head(c, profile)
                assert head == tid
                assert await queue.claim_head(c, head, instance)
            async with orch.begin() as c:
                assert await queue.fence_dispatch(c, tid, instance)
                assert await queue.heartbeat_run_lease(c, tid, instance)
                assert not await queue.fence_dispatch(c, tid, "someone-else")

            # step -> approval -> awaiting -> operator decision
            async with orch.begin() as c:
                step_id, state = await steps.insert_step(
                    c,
                    task_id=tid,
                    seq=1,
                    action_type="click",
                    action_schema_version="1",
                    proposed_action={"type": "click", "ref": "s1e1"},
                    validation_result="valid",
                    policy_class="sensitive",
                )
                assert state == "proposed"
                h = "d" * 64
                appr, _exp = await approvals.insert_pending(
                    c,
                    task_id=tid,
                    step_id=step_id,
                    kind="sensitive_action",
                    action_payload_hash=h,
                    summary="Create customer",
                    payload={},
                    timeout_seconds=1800,
                )
                assert await steps.mark_awaiting_approval(c, step_id, h)
                assert await tasks.orch_to_awaiting_approval(c, tid)
                await audit.append(
                    c,
                    task_id=tid,
                    actor="system",
                    event_type="approval.requested",
                    payload={"approval_id": str(appr)},
                    step_id=step_id,
                )
            async with api.begin() as c:
                assert [a["id"] for a in await approvals.list_pending(c)].count(appr) == 1
                res = await approvals.decide(
                    c,
                    session_token_hash=hashlib.sha256(token).digest(),
                    csrf_hash=hashlib.sha256(csrf).digest(),
                    approval_id=appr,
                    decision="approve",
                    payload_hash=h,
                )
                assert res == "approved"

            # dispatch transaction: fence, consume, step dispatched, audit; result transaction: record + executed
            async with orch.begin() as c:
                assert await queue.fence_dispatch(c, tid, instance)
                assert await approvals.consume(c, appr, h)
                assert not await approvals.consume(c, appr, h)  # single use
                assert await steps.set_state(c, step_id, "dispatched", expect=("approved",))
                await audit.append(
                    c,
                    task_id=tid,
                    actor="system",
                    event_type="action.dispatched",
                    payload={"step_id": str(step_id)},
                    step_id=step_id,
                )
            async with orch.begin() as c:
                row = await steps.get(c, step_id)
                await steps.set_result(
                    c,
                    step_id,
                    state="succeeded",
                    execution_result={
                        "status": "ok",
                        "record_effect": {"kind": "customer", "id": "77"},
                    },
                )
                await task_records.insert_record(
                    c,
                    task_id=tid,
                    step_id=step_id,
                    kind="customer",
                    record_id=str(uuid.uuid4().int % 10**9),
                    dispatched_at=row["started_at"],
                )
                await tasks.orch_append_created_record(
                    c, tid, {"kind": "customer", "id": "77", "step_id": str(step_id)}
                )
                await model_calls.insert_call(
                    c,
                    task_id=tid,
                    step_id=step_id,
                    outcome="step",
                    purpose="next_action",
                    provider="scripted",
                    model="script",
                    prompt_template_version="1",
                    temperature=0,
                    attempts=1,
                    request_sha256="e" * 64,
                )
                await audit.append(
                    c,
                    task_id=tid,
                    actor="worker",
                    event_type="action.executed",
                    payload={"status": "ok"},
                    step_id=step_id,
                )
                assert await tasks.orch_finish_completed(c, tid, "done")

            # verifier
            async with ver.begin() as c:
                claimed = await verification.claim_verifying(c, "verifier-1")
                assert claimed and claimed["id"] == tid and claimed["params"]["scope"] == "customer"
                recs = await verification.record_ids(c, tid)
                assert recs and recs[0]["kind"] == "customer"
                await verification.beat(c, "verifier-1")
            checks = [
                {"record": "customer", "check": c_, "status": "pass"}
                for c_ in ("exists_unique", "id_matches_created", "created_in_window")
            ]
            async with ver.begin() as c:
                assert await verification.complete(
                    c,
                    task_id=tid,
                    overall="pass",
                    safety_violation=False,
                    checks=checks,
                    identity="verifier-1",
                    started_at=datetime.now(UTC),
                )
            async with api.connect() as c:
                t = await tasks.get(c, tid)
                assert (
                    t["status"] == "SUCCEEDED"
                    and t["finished_at"]
                    and t["verifying_started_at"]
                    and t["started_at"]
                )
                rep = await verification.get_report(c, tid)
                assert rep["overall"] == "pass"
                evts = [e["event_type"] for e in await audit_repo.list_for_task(c, tid)]
                assert (
                    evts[0] == "task.created"
                    and evts[-1] == "task.state_changed"
                    and "verification.completed" in evts
                )
        finally:
            for e in (api, orch, ver, owner):
                await e.dispose()

    asyncio.run(scenario())
    # bp-admin verify-audit-chain exits 0 on an intact database
    assert cli.main(["verify-audit-chain"]) == 0
    # and non-zero once a chain is tampered with at the privileged level: every role — even the owner — is bound by
    # the ENABLE ALWAYS audit guards (TC-25.2/25.12), so the only way to break a chain is the documented offline-DBA
    # scenario: ALTER TABLE ... DISABLE TRIGGER ALL by the table owner. verify-audit-chain exists to catch exactly that.
    asyncio.run(_Db_owner_tamper(pg_port))
    assert cli.main(["verify-audit-chain"]) == 1


async def _Db_owner_tamper(port: int) -> None:
    c = await asyncpg.connect(
        host="127.0.0.1", port=port, user="bp_owner", password=PW["bp_owner"], database=DB
    )
    try:
        await c.execute("ALTER TABLE audit_chains DISABLE TRIGGER ALL")
        try:
            await c.execute(
                "UPDATE audit_chains SET last_hash = decode(repeat('ab',32),'hex') WHERE chain_id = (SELECT chain_id FROM audit_chains WHERE chain_id <> '00000000-0000-0000-0000-000000000001' LIMIT 1)"
            )
        finally:
            await c.execute("ALTER TABLE audit_chains ENABLE TRIGGER ALL")
    finally:
        await c.close()


def test_claim_head_says_not_now_on_conflicts(db, pg_port):
    from browserpilot.db import queue
    from browserpilot.db.engine import make_engine

    s = Scenario(db)
    s.to_running()
    other = db.run(
        "bp_api",
        "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('second',$1,$2::jsonb,$3) RETURNING id",
        s.profile,
        LIMITS,
        s.user,
        one=True,
    )["id"]
    db.run("bp_orch", "UPDATE tasks SET params=$2::jsonb WHERE id=$1", other, PARAMS)
    nop = db.run(
        "bp_api",
        "INSERT INTO tasks (instruction, target_profile, limits, created_by) VALUES ('noparams',$1,$2::jsonb,$3) RETURNING id",
        s.profile,
        LIMITS,
        s.user,
        one=True,
    )["id"]

    async def go() -> tuple[bool, bool]:
        eng = make_engine(_url("bp_orch", pg_port), pool_size=1)
        try:
            async with eng.begin() as c:
                unique_conflict = await queue.claim_head(
                    c, other, "o1"
                )  # another task of the profile is RUNNING
            async with eng.begin() as c:
                no_params = await queue.claim_head(c, nop, "o1")  # params not ready: zero rows
            return unique_conflict, no_params
        finally:
            await eng.dispose()

    assert asyncio.run(go()) == (False, False)
    assert (
        db.run("bp_owner", "SELECT status FROM tasks WHERE id=$1", other, one=True)["status"]
        == "PENDING"
    )
