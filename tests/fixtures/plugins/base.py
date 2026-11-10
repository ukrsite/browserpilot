# ruff: noqa: E501
"""BASE fixture contract for the compose test stack (plan S1 "Test harness", QA 2.4 BASE).

Contract (names are the contract; see the docstring of tests/e2e/test_tracer_customer_scope.py):
  edge_url, anon_client, operator_client, auditor_client, sqlx, mock_verify, verify_audit_chain, load_script.

Everything is reached from the host through the per-run compose project ``$COMPOSE_PROJECT_NAME``:
* ``frontend`` and ``mock-app`` publish Docker-assigned ports, found with ``docker compose port``;
* Postgres, mock-verify and the other services sit on internal networks, so the harness reaches them with
  ``docker compose exec`` (``sqlx`` runs asyncpg inside the ``api`` container, ``mock_verify`` runs httpx inside
  the ``verifier`` container) and ``docker compose run`` (``bp-admin`` in the ``migrate`` image).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / "tests" / "fixtures" / "compose-test.env"
SCRIPTS_DIR = ROOT / "tests" / "fixtures" / "scripts"
MOUNTED_SCRIPT = "tracer_customer"  # the file docker-compose.test.yml mounts for the scripted provider
PROFILE_ID = "mock_business_app"
DB_NAME = "browserpilot"

_ROLES = {
    "owner": ("bp_owner", "POSTGRES_BP_OWNER_PASSWORD"),
    "bp_api": ("bp_api", "POSTGRES_BP_API_PASSWORD"),
    "bp_orch": ("bp_orch", "POSTGRES_BP_ORCH_PASSWORD"),
    "bp_verifier": ("bp_verifier", "POSTGRES_BP_VERIFIER_PASSWORD"),
}

_SQL_HELPER = r"""
import asyncio, datetime, decimal, json, sys, uuid
import asyncpg

def conv(value, typ):
    if value is None:
        return None
    n = typ.name
    if n == "uuid" and isinstance(value, str):
        return uuid.UUID(value)
    if n in ("int2", "int4", "int8") and isinstance(value, str):
        return int(value)
    if n in ("timestamptz", "timestamp") and isinstance(value, str):
        return datetime.datetime.fromisoformat(value)
    return value

def enc(o):
    if isinstance(o, (datetime.datetime, datetime.date)):
        return o.isoformat()
    if isinstance(o, (uuid.UUID, decimal.Decimal)):
        return str(o)
    if isinstance(o, (bytes, bytearray, memoryview)):
        return bytes(o).hex()
    return str(o)

async def main():
    req = json.load(sys.stdin)
    try:
        conn = await asyncpg.connect(req["dsn"], timeout=15)
        try:
            for t in ("jsonb", "json"):
                await conn.set_type_codec(t, encoder=str, decoder=json.loads, schema="pg_catalog")
            out = []
            async with conn.transaction():
                for sql, params in req["statements"]:
                    st = await conn.prepare(sql)
                    args = [conv(p, t) for p, t in zip(params, st.get_parameters())]
                    if st.get_attributes():
                        out = [dict(r) for r in await st.fetch(*args)]
                    else:
                        await conn.execute(sql, *args)
                        out = []
            print(json.dumps({"rows": out}, default=enc))
        finally:
            await conn.close()
    except asyncpg.PostgresError as exc:
        print(json.dumps({"error": {"sqlstate": exc.sqlstate, "message": str(exc)}}))
    except Exception as exc:  # connection and helper failures are not SQL errors
        print(json.dumps({"fatal": f"{type(exc).__name__}: {exc}"}))

asyncio.run(main())
"""

_VERIFY_HELPER = r"""
import json, os, sys
import httpx
req = json.load(sys.stdin)
r = httpx.get(os.environ["BP_VERIFIER_MOCK_VERIFY_URL"] + req["path"],
              headers={"Authorization": "Bearer " + os.environ["BP_VERIFIER_API_KEY"]}, timeout=15)
print(json.dumps({"status": r.status_code, "body": r.text}))
"""


class SqlxError(Exception):
    """A SQL statement failed; ``sqlstate`` is the PostgreSQL SQLSTATE."""

    def __init__(self, sqlstate: str | None, message: str) -> None:
        super().__init__(f"SQLSTATE {sqlstate}: {message}")
        self.sqlstate = sqlstate


def _env_file() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class Stack:
    """Thin wrapper around ``docker compose -p $COMPOSE_PROJECT_NAME`` for the test stack."""

    def __init__(self) -> None:
        project = os.environ.get("COMPOSE_PROJECT_NAME", "").strip()
        if not project:
            raise RuntimeError("COMPOSE_PROJECT_NAME is not set; refusing to touch any compose project")
        self.project = project
        self.env = _env_file()
        self.base = [
            "docker", "compose", "-p", project, "--env-file", str(ENV_FILE),
            "-f", str(ROOT / "docker-compose.yml"), "-f", str(ROOT / "docker-compose.test.yml"),
        ]

    def run(self, *args: str, input: str | None = None, timeout: int = 120, check: bool = True):  # noqa: A002
        proc = subprocess.run(
            [*self.base, *args], input=input, capture_output=True, text=True, cwd=ROOT, timeout=timeout
        )
        if check and proc.returncode != 0:
            raise RuntimeError(f"docker compose {' '.join(args)} failed ({proc.returncode}): {proc.stderr[-2000:]}")
        return proc

    def host_port(self, service_port: str) -> str:
        service, _, port = service_port.partition(":")
        out = self.run("port", service, port).stdout.strip().splitlines()[0]
        return "127.0.0.1:" + out.rsplit(":", 1)[1]


@pytest.fixture(scope="session")
def stack() -> Stack:
    return Stack()


# Both URLs are function-scoped on purpose: a kill+start cycle re-publishes the container on a NEW
# Docker-assigned host port while the session-cached value keeps pointing at the old one (see plugins/kill.py).
@pytest.fixture
def edge_url(stack: Stack) -> str:
    service = os.environ.get("BP_EDGE_SERVICE", "frontend:3000")
    return "http://" + stack.host_port(service)


@pytest.fixture
def mock_url(stack: Stack) -> str:
    return "http://" + stack.host_port("mock-app:8081")


@pytest.fixture(scope="session")
def _origin(stack: Stack) -> str:
    return stack.env.get("BP_API_PUBLIC_ORIGIN", "http://localhost:3000")


def _sqlx_run(
    stack: Stack, role: str, statements: list[tuple[str, list[Any]]], *, timeout: int = 120
) -> list[dict[str, Any]]:
    user, pw_key = _ROLES[role]
    dsn = f"postgresql://{user}:{stack.env[pw_key]}@postgres:5432/{DB_NAME}"
    payload = json.dumps({"dsn": dsn, "statements": statements})
    proc = stack.run("exec", "-T", "api", "python", "-c", _SQL_HELPER, input=payload, check=False, timeout=timeout)
    lines = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or not lines:
        raise RuntimeError(f"sqlx exec failed ({proc.returncode}): {proc.stderr[-1500:]}")
    res = json.loads(lines[-1])
    if "error" in res:
        raise SqlxError(res["error"]["sqlstate"], res["error"]["message"])
    if "fatal" in res:
        raise RuntimeError(res["fatal"])
    return res["rows"]


def _to_dollar(sql: str, params: list[Any] | None) -> tuple[str, list[Any]]:
    params = [json.dumps(p) if isinstance(p, dict) else p for p in (params or [])]
    counter = iter(range(1, len(params) + 1))
    return re.sub(r"%s", lambda _m: f"${next(counter)}", sql), params


@pytest.fixture(scope="session")
def sqlx_factory(stack: Stack):
    def factory(role: str):
        if role not in _ROLES:
            raise KeyError(f"unknown sqlx role {role!r}; known: {sorted(_ROLES)}")

        def run(sql: str, params: list[Any] | None = None, *, timeout: int = 120) -> list[dict[str, Any]]:
            return _sqlx_run(stack, role, [_to_dollar(sql, params)], timeout=timeout)

        return run

    return factory


def _profile_statement() -> tuple[str, list[Any]]:
    from browserpilot.profiles.loader import load_profiles, profile_config_sha256

    profile = load_profiles(ROOT / "config" / "profiles.yaml", {"mock-app", "localhost"})[PROFILE_ID]
    sql = (
        "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path, "
        "default_currency, credential_ref_names, config, config_sha256) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET display_name = EXCLUDED.display_name, origin = EXCLUDED.origin, "
        "allowed_path_prefixes = EXCLUDED.allowed_path_prefixes, login_path = EXCLUDED.login_path, "
        "default_currency = EXCLUDED.default_currency, credential_ref_names = EXCLUDED.credential_ref_names, "
        "config = EXCLUDED.config, config_sha256 = EXCLUDED.config_sha256, updated_at = now()"
    )
    params = [
        profile.id, profile.display_name, profile.origin, profile.allowed_path_prefixes,
        profile.login_path, profile.default_currency, profile.credential_ref_names,
        profile.model_dump(mode="json"), profile_config_sha256(profile),
    ]
    return _to_dollar(sql, params)


_GUARDED = ("tasks", "audit_events", "audit_chains", "task_records", "verification_reports")  # every table with a truncate guard (S2 0002/0003)
_RESET_STATEMENTS = [
    *[(f"ALTER TABLE {t} DISABLE TRIGGER USER", []) for t in _GUARDED],
    (
        "TRUNCATE tasks, audit_events, audit_chains, task_records, verification_reports, login_throttle "
        "RESTART IDENTITY CASCADE",
        [],
    ),
    (  # noqa: S608 - static table names, no user input
        "DO $$ DECLARE r record; BEGIN FOR r IN SELECT c.relname, t.tgname FROM pg_trigger t "
        "JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relname = ANY(ARRAY["
        + ",".join(f"'{t}'" for t in _GUARDED)
        + "]) LOOP EXECUTE format('ALTER TABLE %I ENABLE ALWAYS TRIGGER %I', r.relname, r.tgname); "
        "END LOOP; END $$",
        [],
    ),
]


def _ensure_users(stack: Stack) -> None:
    owner = lambda sql, params=None: _sqlx_run(stack, "owner", [_to_dollar(sql, params)])  # noqa: E731
    for username, role, pw_key in (
        ("olivia", "operator", "BP_TEST_OPERATOR_PASSWORD"),
        ("rita", "auditor", "BP_TEST_AUDITOR_PASSWORD"),
    ):
        if owner("SELECT 1 AS x FROM users WHERE username = %s", [username]):
            continue
        # bp-admin code path (bp_owner via BP_MIGRATE_DATABASE_URL), password on stdin
        stack.run(
            "run", "--rm", "--no-deps", "-T", "migrate",
            "bp-admin", "create-user", username, "--role", role, "--password-stdin",
            input=stack.env[pw_key] + "\n",
        )


@pytest.fixture(scope="session")
def _bp_users(stack: Stack) -> None:
    _ensure_users(stack)


@pytest.fixture
def bp_base(stack: Stack, _bp_users: None) -> None:
    """Per-test BASE: mock reset, BrowserPilot DB restored by the owner connection, profile row inserted."""
    token = stack.env["MOCK_TEST_TOKEN"]
    # A KILL-restarted mock-app is published on a NEW Docker-assigned port (see plugins/kill.py), so the URL is
    # resolved per test instead of trusting the session-cached mock_url fixture; the retry covers the moment a
    # container is back but not yet listening.
    deadline = time.monotonic() + 60
    while True:
        try:
            r = httpx.post(f"http://{stack.host_port('mock-app:8081')}/__test__/reset",
                           params={"force": "true"}, headers={"X-Test-Token": token}, timeout=60)
            break
        except httpx.TransportError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    assert r.status_code == 200, f"mock reset failed: {r.status_code} {r.text}"
    _sqlx_run(stack, "owner", [*_RESET_STATEMENTS, _profile_statement()])


@pytest.fixture
def sqlx(sqlx_factory, bp_base):
    return sqlx_factory


@pytest.fixture
def anon_client(edge_url: str, _origin: str, bp_base):
    with httpx.Client(base_url=edge_url, headers={"Origin": _origin}, timeout=30) as c:
        yield c


def _logged_in(edge_url: str, origin: str, username: str, password: str) -> httpx.Client:
    c = httpx.Client(base_url=edge_url, headers={"Origin": origin}, timeout=30)
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"login as {username} failed: {r.status_code} {r.text}"
    c.csrf_token = r.json()["csrf_token"]  # type: ignore[attr-defined]
    return c


@pytest.fixture
def operator_client(edge_url: str, _origin: str, stack: Stack, bp_base):
    c = _logged_in(edge_url, _origin, "olivia", stack.env["BP_TEST_OPERATOR_PASSWORD"])
    yield c
    c.close()


@pytest.fixture
def auditor_client(edge_url: str, _origin: str, stack: Stack, bp_base):
    c = _logged_in(edge_url, _origin, "rita", stack.env["BP_TEST_AUDITOR_PASSWORD"])
    yield c
    c.close()


@pytest.fixture
def mock_verify(stack: Stack, bp_base):
    def call(path: str) -> httpx.Response:
        proc = stack.run(
            "exec", "-T", "verifier", "python", "-c", _VERIFY_HELPER, input=json.dumps({"path": path})
        )
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        return httpx.Response(res["status"], content=res["body"].encode(), headers={"content-type": "application/json"})

    return call


@pytest.fixture
def verify_audit_chain(stack: Stack, bp_base):
    def run() -> int:
        proc = stack.run("run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "verify-audit-chain", check=False)
        return proc.returncode

    return run


@pytest.fixture
def load_script(stack: Stack, bp_base):
    """The scripted provider reads the script file docker-compose.test.yml mounts at start-up and keeps a step
    cursor for the process lifetime, so loading (re)starts the orchestrator to rewind it to step 1."""

    def load(name: str) -> dict[str, Any]:
        path = SCRIPTS_DIR / f"{name}.json"
        if not path.exists():
            raise FileNotFoundError(path)
        if name != MOUNTED_SCRIPT:
            raise NotImplementedError(f"only the mounted script {MOUNTED_SCRIPT!r} is available in S1")
        stack.run("restart", "-t", "5", "orchestrator")
        return json.loads(path.read_text())

    return load
