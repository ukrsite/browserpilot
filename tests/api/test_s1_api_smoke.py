# ruff: noqa: E501
"""Slice 1 API smoke tests: real FastAPI app (httpx ASGITransport) against a REAL PostgreSQL 16 with migrations.

The API connects ONLY as bp_api. The operator user is created through the admin code path (bp-admin create-user);
approval rows are inserted by the schema owner (the orchestrator is not part of this test). Skipped without docker.
No TC tags: S1 owns 0 TCs.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
from browserpilot.admin import cli as admin_cli
from browserpilot.api.app import create_app
from browserpilot.api.settings import ApiSettings

pytestmark = pytest.mark.int

ROOT = Path(__file__).resolve().parents[2]
PW = {"bp_owner": "ow-pw", "bp_api": "api-pw", "bp_orch": "orch-pw", "bp_verifier": "ver-pw"}
DB = "browserpilot"
ORIGIN = "http://localhost:3000"
OP_USER, OP_PW = "operator1", "correct-horse-battery"
AUD_USER, AUD_PW = "auditor1", "another-long-password"


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def _url(role: str, port: int) -> str:
    return f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{port}/{DB}"


async def _ping(port: int) -> None:
    c = await asyncpg.connect(
        host="127.0.0.1", port=port, user="bp_owner", password=PW["bp_owner"], database=DB
    )
    await c.close()


@pytest.fixture(scope="module")
def pg_port():
    if shutil.which("docker") is None or _docker("info", check=False).returncode != 0:
        pytest.skip("docker is not available")
    name = f"bp-s1-api-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    _docker(
        "run", "-d", "--rm", "--name", name,
        "-e", "POSTGRES_PASSWORD=bootstrap-pw", "-e", f"POSTGRES_DB={DB}",
        "-e", f"POSTGRES_BP_OWNER_PASSWORD={PW['bp_owner']}",
        "-e", f"POSTGRES_BP_API_PASSWORD={PW['bp_api']}",
        "-e", f"POSTGRES_BP_ORCH_PASSWORD={PW['bp_orch']}",
        "-e", f"POSTGRES_BP_VERIFIER_PASSWORD={PW['bp_verifier']}",
        "-v", f"{ROOT / 'infra/postgres/init'}:/docker-entrypoint-initdb.d:ro",
        "-p", "127.0.0.1::5432", "postgres:16-alpine",
    )  # fmt: skip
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
            env={**os.environ, "BP_MIGRATE_DATABASE_URL": _url("bp_owner", port)},
            cwd=ROOT / "backend",
        )
        yield port
    finally:
        _docker("rm", "-f", name, check=False)


async def _owner(port: int, sql: str, *args):
    c = await asyncpg.connect(
        host="127.0.0.1", port=port, user="bp_owner", password=PW["bp_owner"], database=DB
    )
    try:
        return await c.fetch(sql, *args)
    finally:
        await c.close()


async def _new_profile(port: int) -> str:
    pid = f"prof_{uuid.uuid4().hex[:10]}"
    await _owner(
        port,
        """INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path,
           default_currency, credential_ref_names, config, config_sha256)
           VALUES ($1,'p','http://mock-app:8081','{/app/}','/app/login','USD','{a,b}','{}'::jsonb,$2)""",
        pid, "0" * 64,
    )  # fmt: skip
    return pid


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def users(pg_port):
    os.environ["BP_MIGRATE_DATABASE_URL"] = _url("bp_owner", pg_port)
    try:
        await admin_cli.create_user(OP_USER, "operator", OP_PW)
        await admin_cli.create_user(AUD_USER, "auditor", AUD_PW)
    finally:
        os.environ.pop("BP_MIGRATE_DATABASE_URL", None)


@pytest_asyncio.fixture
async def app(pg_port, users) -> AsyncIterator:
    settings = ApiSettings(
        database_url=_url("bp_api", pg_port), public_origin=ORIGIN, cookie_secure=False
    )  # type: ignore[arg-type]
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _login(c: httpx.AsyncClient, user=OP_USER, pw=OP_PW) -> str:
    r = await c.post(
        "/api/auth/login", json={"username": user, "password": pw}, headers={"Origin": ORIGIN}
    )
    assert r.status_code == 200, r.text
    return r.json()["csrf_token"]


def _h(csrf: str | None, **extra: str) -> dict[str, str]:
    h = {"Origin": ORIGIN, **extra}
    if csrf:
        h["X-CSRF-Token"] = csrf
    return h


# --------------------------------------------------------------------------- tests


async def test_health_and_ready(app):
    async with _client(app) as c:
        assert (await c.get("/health")).json() == {"status": "ok"}
        r = await c.get("/ready")
        assert r.status_code == 200, r.text
        # S6 extends the readiness set; the S1 checks must still be green within it
        checks = r.json()["checks"]
        assert checks["postgres"] == "ok" and checks["migrations"] == "ok"


async def test_login_success_sets_cookie_and_session(app, pg_port):
    async with _client(app) as c:
        r = await c.post(
            "/api/auth/login",
            json={"username": OP_USER, "password": OP_PW},
            headers={"Origin": ORIGIN},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["user"]["role"] == "operator" and body["csrf_token"]
        cookie = r.headers["set-cookie"]
        assert "bp_session=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
        assert "password" not in r.text.lower()
        s = await c.get("/api/auth/session")
        assert s.status_code == 200 and s.json()["csrf_token"] == body["csrf_token"]
    # only the sha256 of the token is stored
    rows = await _owner(pg_port, "SELECT length(token_hash) AS n FROM sessions")
    assert rows and all(r["n"] == 32 for r in rows)


async def test_login_failures_are_identical_and_throttled(app):
    async with _client(app) as c:
        bad_pw = await c.post(
            "/api/auth/login",
            json={"username": OP_USER, "password": "wrong-password-x"},
            headers={"Origin": ORIGIN},
        )
        unknown = await c.post(
            "/api/auth/login",
            json={"username": "nobody-here", "password": "wrong-password-x"},
            headers={"Origin": ORIGIN},
        )
        assert bad_pw.status_code == unknown.status_code == 401
        assert (
            bad_pw.json()["error"]["code"]
            == unknown.json()["error"]["code"]
            == "INVALID_CREDENTIALS"
        )
        assert bad_pw.json()["error"]["message"] == unknown.json()["error"]["message"]
        no_origin = await c.post("/api/auth/login", json={"username": OP_USER, "password": OP_PW})
        assert no_origin.status_code == 403 and no_origin.json()["error"]["code"] == "CSRF_FAILED"
        # lock a throwaway name: 5 failures, then even the right password style is refused with 429
        name = f"ghost-{uuid.uuid4().hex[:8]}"
        codes = [
            (
                await c.post(
                    "/api/auth/login",
                    json={"username": name, "password": "x" * 12},
                    headers={"Origin": ORIGIN},
                )
            ).status_code
            for _ in range(5)
        ]
        assert codes == [401] * 5
        r = await c.post(
            "/api/auth/login",
            json={"username": name, "password": "x" * 12},
            headers={"Origin": ORIGIN},
        )
        assert r.status_code == 429 and r.json()["error"]["code"] == "LOGIN_THROTTLED"
        assert "Retry-After" in r.headers


async def test_no_session_is_401(app):
    async with _client(app) as c:
        r = await c.post("/api/tasks", json={"instruction": "x"}, headers={"Origin": ORIGIN})
        assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
        assert (await c.get("/api/approvals")).status_code == 401
        assert (await c.get(f"/api/tasks/{uuid.uuid4()}")).status_code == 401


async def test_missing_or_wrong_csrf_is_403(app, pg_port):
    prof = await _new_profile(pg_port)
    async with _client(app) as c:
        csrf = await _login(c)
        body = {"instruction": "create customer A", "target_profile": prof}
        r = await c.post("/api/tasks", json=body, headers={"Origin": ORIGIN})
        assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED"
        r = await c.post("/api/tasks", json=body, headers=_h("wrong-token"))
        assert r.status_code == 403
        r = await c.post(
            "/api/tasks", json=body, headers={"X-CSRF-Token": csrf, "Origin": "http://evil.example"}
        )
        assert r.status_code == 403
        assert (await c.post("/api/tasks", json=body, headers=_h(csrf))).status_code == 201


async def test_body_over_64kib_is_413_before_parsing(app):
    async with _client(app) as c:
        csrf = await _login(c)
        # not even valid JSON: a 413 proves the cap is enforced before parsing / auth
        r = await c.post(
            "/api/tasks",
            content=b"{" + b"a" * 70_000,
            headers={**_h(csrf), "Content-Type": "application/json"},
        )
        assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
        assert r.headers["cache-control"] == "no-store" and r.headers["x-request-id"]


async def test_validation_errors_are_422(app, pg_port):
    prof = await _new_profile(pg_port)
    async with _client(app) as c:
        csrf = await _login(c)
        for body in (
            {"instruction": "ok", "target_profile": prof, "extra": 1},  # unknown field
            {"instruction": "x" * 2001, "target_profile": prof},  # too long
            {"instruction": "   ", "target_profile": prof},  # blank
            {"instruction": "ok", "target_profile": "no_such_profile"},  # unknown profile
            {"instruction": 5, "target_profile": prof},  # wrong type
            {},
        ):
            r = await c.post("/api/tasks", json=body, headers=_h(csrf))
            assert r.status_code == 422, body
            err = r.json()["error"]
            assert err["code"] == "VALIDATION_ERROR" and err["details"]["fields"]
        r = await c.post(
            "/api/tasks",
            json={"instruction": "ok", "target_profile": prof},
            headers=_h(csrf, **{"Idempotency-Key": "bad key!"}),
        )
        assert r.status_code == 422


async def test_create_task_row_audit_and_get(app, pg_port):
    prof = await _new_profile(pg_port)
    async with _client(app) as c:
        csrf = await _login(c)
        r = await c.post(
            "/api/tasks",
            json={"instruction": "create customer Beta Heating", "target_profile": prof},
            headers=_h(csrf),
        )
        assert r.status_code == 201, r.text
        t = r.json()
        assert t["status"] == "PENDING" and t["params"] is None and t["queue_position"] == 1
        assert t["limits"] == {
            "max_steps": 40,
            "max_wall_clock_seconds": 600,
            "max_consecutive_failures": 3,
            "approval_timeout_seconds": 1800,
        }
        assert r.headers["location"] == f"/api/tasks/{t['id']}"
        g = await c.get(f"/api/tasks/{t['id']}")
        assert g.status_code == 200 and g.json()["id"] == t["id"]
        assert (await c.get(f"/api/tasks/{uuid.uuid4()}")).json()["error"]["code"] == "NOT_FOUND"
    rows = await _owner(
        pg_port,
        "SELECT status::text AS s, target_profile FROM tasks WHERE id = $1",
        uuid.UUID(t["id"]),
    )
    assert rows[0]["s"] == "PENDING" and rows[0]["target_profile"] == prof
    ev = await _owner(
        pg_port,
        "SELECT event_type::text AS e, actor::text AS a FROM audit_events WHERE task_id = $1",
        uuid.UUID(t["id"]),
    )
    assert [(e["e"], e["a"]) for e in ev] == [("task.created", "user")]


async def test_idempotency_key(app, pg_port):
    prof = await _new_profile(pg_port)
    key = {"Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    async with _client(app) as c:
        csrf = await _login(c)
        body = {"instruction": "create customer Gamma", "target_profile": prof}
        first = await c.post("/api/tasks", json=body, headers=_h(csrf, **key))
        again = await c.post("/api/tasks", json=body, headers=_h(csrf, **key))
        assert first.status_code == 201 and again.status_code == 200
        assert (
            again.headers["idempotent-replay"] == "true"
            and again.json()["id"] == first.json()["id"]
        )
        other = await c.post(
            "/api/tasks", json={**body, "instruction": "different"}, headers=_h(csrf, **key)
        )
        assert (
            other.status_code == 422 and other.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        )
    n = await _owner(
        pg_port,
        "SELECT count(*) AS n FROM tasks WHERE idempotency_key = $1",
        key["Idempotency-Key"],
    )
    assert n[0]["n"] == 1


async def test_auditor_cannot_mutate(app, pg_port):
    prof = await _new_profile(pg_port)
    async with _client(app) as c:
        csrf = await _login(c, AUD_USER, AUD_PW)
        r = await c.post(
            "/api/tasks", json={"instruction": "x", "target_profile": prof}, headers=_h(csrf)
        )
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
        assert (await c.get("/api/approvals")).status_code == 200  # read allowed
    ev = await _owner(
        pg_port, "SELECT count(*) AS n FROM audit_events WHERE event_type = 'access.denied'"
    )
    assert ev[0]["n"] >= 1


async def _awaiting_approval(app, pg_port, c: httpx.AsyncClient, csrf: str) -> tuple[str, str, str]:
    """Create a task through the API, then (as owner, standing in for the orchestrator) make it AWAITING_APPROVAL with a pending approval."""
    prof = await _new_profile(pg_port)
    r = await c.post(
        "/api/tasks",
        json={"instruction": "create customer Beta Heating", "target_profile": prof},
        headers=_h(csrf),
    )
    task_id = uuid.UUID(r.json()["id"])
    step_id = uuid.uuid4()
    h = "ab" * 32
    await _owner(
        pg_port,
        """UPDATE tasks SET status = 'RUNNING', params_schema_version = '1',
           params = '{"scope":"customer","customer":{"name":"Beta Heating","name_normalized":"beta heating"}}'::jsonb
           WHERE id = $1""",
        task_id,
    )
    await _owner(
        pg_port,
        """INSERT INTO task_steps (id, task_id, seq, action_type, action_schema_version, proposed_action, validation_result, state)
           VALUES ($1,$2,1,'request_approval','1','{}'::jsonb,'valid','awaiting_approval')""",
        step_id, task_id,
    )  # fmt: skip
    await _owner(
        pg_port,
        """INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at)
           VALUES ($1,$2,'sensitive_action',$3,'Create customer','{"v":1,"fields":[]}'::jsonb, now() + interval '30 min')""",
        task_id, step_id, h,
    )  # fmt: skip
    await _owner(pg_port, "UPDATE tasks SET status = 'AWAITING_APPROVAL' WHERE id = $1", task_id)
    aid = (await _owner(pg_port, "SELECT id FROM approvals WHERE task_id = $1", task_id))[0]["id"]
    return str(task_id), str(aid), h


async def test_approvals_list_and_decision_approve(app, pg_port):
    async with _client(app) as c:
        csrf = await _login(c)
        task_id, aid, h = await _awaiting_approval(app, pg_port, c, csrf)
        items = (await c.get("/api/approvals")).json()["items"]
        mine = next(i for i in items if i["id"] == aid)
        assert (
            mine["payload_hash"] == h
            and mine["payload"] == {"v": 1, "fields": []}
            and mine["status"] == "pending"
        )
        url = f"/api/approvals/{aid}/decision"
        # wrong hash: no state change
        r = await c.post(
            url, json={"decision": "approve", "payload_hash": "cd" * 32}, headers=_h(csrf)
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_HASH_MISMATCH"
        # no csrf / bad body
        assert (
            await c.post(
                url, json={"decision": "approve", "payload_hash": h}, headers={"Origin": ORIGIN}
            )
        ).status_code == 403
        assert (
            await c.post(url, json={"decision": "maybe", "payload_hash": h}, headers=_h(csrf))
        ).status_code == 422
        r = await c.post(
            url,
            json={"decision": "approve", "payload_hash": h, "reason": "looks right"},
            headers=_h(csrf),
        )
        assert r.status_code == 200, r.text
        assert (
            r.json()["approval"]["status"] == "approved" and r.json()["task"]["status"] == "RUNNING"
        )
        assert r.json()["approval"]["decided_by"]["username"] == OP_USER
        r = await c.post(url, json={"decision": "approve", "payload_hash": h}, headers=_h(csrf))
        assert r.status_code == 409 and r.json()["error"]["code"] == "APPROVAL_ALREADY_DECIDED"
        assert r.json()["error"]["details"]["status"] == "approved"
        assert aid not in [i["id"] for i in (await c.get("/api/approvals")).json()["items"]]
        unknown = await c.post(
            f"/api/approvals/{uuid.uuid4()}/decision",
            json={"decision": "approve", "payload_hash": h},
            headers=_h(csrf),
        )
        assert unknown.status_code == 404


async def test_decision_reject_and_auditor_forbidden(app, pg_port):
    async with _client(app) as c, _client(app) as aud:
        csrf = await _login(c)
        acsrf = await _login(aud, AUD_USER, AUD_PW)
        task_id, aid, h = await _awaiting_approval(app, pg_port, c, csrf)
        url = f"/api/approvals/{aid}/decision"
        r = await aud.post(url, json={"decision": "approve", "payload_hash": h}, headers=_h(acsrf))
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
        r = await c.post(
            url, json={"decision": "reject", "payload_hash": h, "reason": "no"}, headers=_h(csrf)
        )
        assert r.status_code == 200, r.text
        assert r.json()["approval"]["status"] == "rejected"
        assert (
            r.json()["task"]["status"] == "FAILED"
            and r.json()["task"]["failure_reason"] == "APPROVAL_REJECTED"
        )


async def test_logout_revokes_session(app):
    async with _client(app) as c:
        csrf = await _login(c)
        r = await c.post("/api/auth/logout", headers=_h(csrf))
        assert r.status_code == 204
        assert (await c.get("/api/auth/session")).status_code == 401


async def test_startup_refuses_non_api_role(pg_port, users):
    settings = ApiSettings(
        database_url=_url("bp_orch", pg_port), public_origin=ORIGIN, cookie_secure=False
    )  # type: ignore[arg-type]
    application = create_app(settings)
    with pytest.raises(RuntimeError, match="bp_api"):
        async with application.router.lifespan_context(application):
            pass
