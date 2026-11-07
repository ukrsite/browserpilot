# ruff: noqa: E501
"""BrowserPilot database role fixtures (plan S2 "Fixtures", QA 2.4 ROLE:<r> and SQLX).

A throwaway ``postgres:16-alpine`` container per pytest session, initialised with
``infra/postgres/init/01-roles.sh`` and migrated to head with ``alembic upgrade head`` as ``bp_owner`` (the
same path the ``migrate`` compose service takes). It is independent of the compose stack, so it never touches a
compose project and parallel slices cannot collide (random container name, Docker-assigned host port).

Fixtures (names are the contract)
  ROLE:<r>   ``bp_owner``, ``bp_api``, ``bp_orch``, ``bp_verifier``: a persistent connection as that login role.
             ``.run(sql, *args)`` rows; ``.one``; ``.val``; ``.sqlstate`` (None when the statement succeeds);
             ``.tx([(sql, args), ...])`` one transaction; ``.error`` (the PostgresError or None).
  SQLX       raw executor for any role plus the bootstrap superuser (``"postgres"``); ``SQLX.run(role, sql, ...)``,
             ``SQLX.sqlstate(role, sql, ...)``, ``SQLX.shift(...)`` (owner-SQL time shifts, backwards only),
             ``SQLX.new_connection(role)`` (a separate session, for concurrency), ``SQLX.port``.
  clean_db   restores BASE: an owner transaction disables the user triggers, ``TRUNCATE ... RESTART IDENTITY
             CASCADE``, re-enables each trigger in its original mode (``ENABLE ALWAYS`` stays ALWAYS).
  scn        scenario factory: users, sessions, profiles and tasks driven through the real roles.

Skipped when docker is unavailable. The connections run on one private event loop driven synchronously, so the
tests stay plain functions.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import pytest

ROOT = Path(__file__).resolve().parents[3]
DB = "browserpilot"
IMAGE = "postgres:16-alpine"
PW = {
    "bp_owner": "ow-pw",
    "bp_api": "api-pw",
    "bp_orch": "orch-pw",
    "bp_verifier": "ver-pw",
    "postgres": "bootstrap-pw",
}
LIMITS = {
    "max_steps": 40,
    "max_wall_clock_seconds": 600,
    "max_consecutive_failures": 3,
    "approval_timeout_seconds": 1800,
}
SCOPE_CUSTOMER = {
    "scope": "customer",
    "customer": {"name": "Beta Heating", "name_normalized": "beta heating"},
}
PASS_CHECK = [{"record": "customer", "check": "exists_unique", "status": "pass"}]
ALL_STATES = (
    "PENDING",
    "RUNNING",
    "AWAITING_APPROVAL",
    "VERIFYING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
)

_LOOP = asyncio.new_event_loop()


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def _jenc(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v)


async def _connect(port: int, role: str) -> asyncpg.Connection:
    c = await asyncpg.connect(
        host="127.0.0.1", port=port, user=role, password=PW[role], database=DB, timeout=30
    )
    for t in ("jsonb", "json"):
        await c.set_type_codec(t, encoder=_jenc, decoder=json.loads, schema="pg_catalog")
    return c


class Conn:
    """A persistent connection to the test database as one role, driven synchronously."""

    def __init__(self, port: int, role: str) -> None:
        self.port = port
        self.role = role
        self._c: asyncpg.Connection | None = None
        self.error: asyncpg.PostgresError | None = None

    async def _aconn(self) -> asyncpg.Connection:
        if self._c is None or self._c.is_closed():
            self._c = await _connect(self.port, self.role)
        return self._c

    def _conn(self) -> asyncpg.Connection:
        if self._c is None or self._c.is_closed():
            self._c = _LOOP.run_until_complete(_connect(self.port, self.role))
        return self._c

    def run(self, sql: str, *args: Any) -> list[asyncpg.Record]:
        self.error = None
        return _LOOP.run_until_complete(self._conn().fetch(sql, *args))

    def one(self, sql: str, *args: Any) -> asyncpg.Record | None:
        rows = self.run(sql, *args)
        return rows[0] if rows else None

    def val(self, sql: str, *args: Any) -> Any:
        r = self.one(sql, *args)
        return None if r is None else r[0]

    def tx(self, statements: list[tuple[str, tuple[Any, ...]]]) -> list[list[asyncpg.Record]]:
        async def go() -> list[list[asyncpg.Record]]:
            c = await self._aconn()
            out = []
            async with c.transaction():
                for sql, args in statements:
                    out.append(await c.fetch(sql, *args))
            return out

        self.error = None
        return _LOOP.run_until_complete(go())

    def attempt(self, sql: str, *args: Any) -> str | None:
        """Run a statement that is expected to fail. Returns the SQLSTATE, or None when it succeeded.
        The PostgresError is kept in ``.error`` (message inspection)."""
        self.error = None
        try:
            _LOOP.run_until_complete(self._conn().fetch(sql, *args))
        except asyncpg.PostgresError as exc:
            self.error = exc
            return exc.sqlstate
        return None

    sqlstate = attempt

    def attempt_tx(self, statements: list[tuple[str, tuple[Any, ...]]]) -> str | None:
        self.error = None
        try:
            self.tx(statements)
        except asyncpg.PostgresError as exc:
            self.error = exc
            return exc.sqlstate
        return None

    def close(self) -> None:
        if self._c is not None and not self._c.is_closed():
            _LOOP.run_until_complete(self._c.close())
        self._c = None


class Sqlx:
    """Raw SQL executor per role (QA SQLX): returns rows or the SQLSTATE."""

    def __init__(self, port: int) -> None:
        self.port = port
        self._conns: dict[str, Conn] = {}
        self._engines: dict[str, Any] = {}

    def conn(self, role: str) -> Conn:
        if role not in self._conns:
            self._conns[role] = Conn(self.port, role)
        return self._conns[role]

    def run(self, role: str, sql: str, *args: Any) -> list[asyncpg.Record]:
        return self.conn(role).run(sql, *args)

    def one(self, role: str, sql: str, *args: Any) -> asyncpg.Record | None:
        return self.conn(role).one(sql, *args)

    def val(self, role: str, sql: str, *args: Any) -> Any:
        return self.conn(role).val(sql, *args)

    def sqlstate(self, role: str, sql: str, *args: Any) -> str | None:
        return self.conn(role).attempt(sql, *args)

    def message(self, role: str) -> str:
        e = self.conn(role).error
        return "" if e is None else str(e)

    def tx_as(self, role: str, statements: list[tuple[str, tuple[Any, ...]]]):
        return self.conn(role).tx(statements)

    def arun(self, coro):
        """Drive a coroutine on the private loop (used for repository code and concurrency scenarios)."""
        return _LOOP.run_until_complete(coro)

    def engine(self, role: str):
        """SQLAlchemy async engine for ``role`` (repositories are exercised through the real db layer)."""
        from sqlalchemy.ext.asyncio import create_async_engine

        if role not in self._engines:
            self._engines[role] = create_async_engine(
                f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{self.port}/{DB}", pool_size=4
            )
        return self._engines[role]

    def with_conn(self, role: str, fn, *, commit: bool = True):
        """Run ``async fn(conn)`` in one transaction as ``role``; rolls back on an exception or ``commit=False``."""

        async def go():
            eng = self.engine(role)
            async with eng.connect() as conn:
                trans = await conn.begin()
                try:
                    out = await fn(conn)
                except BaseException:
                    await trans.rollback()
                    raise
                if commit:
                    await trans.commit()
                else:
                    await trans.rollback()
                return out

        return self.arun(go())

    def new_connection(self, role: str) -> Conn:
        return Conn(self.port, role)

    def shift(self, table: str, column: str, where: str, seconds: int, *args: Any) -> None:
        """Owner-SQL time shift, backwards only (QA CLK): moves ``column`` earlier by ``seconds``."""
        if seconds < 0:
            raise ValueError("time shifts only move backwards")
        self.run(
            "bp_owner",
            f"UPDATE {table} SET {column} = {column} - make_interval(secs => {int(seconds)}) WHERE {where}",
            *args,
        )

    def close(self) -> None:
        for c in self._conns.values():
            c.close()
        for e in self._engines.values():
            _LOOP.run_until_complete(e.dispose())


def _tables_and_triggers(owner: Conn) -> tuple[list[str], list[tuple[str, str, str]]]:
    tables = [
        r["relname"]
        for r in owner.run(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND c.relname NOT IN ('alembic_version', 'audit_type_policy') ORDER BY 1"
        )
    ]
    trig = [
        (r["relname"], r["tgname"], r["tgenabled"].decode() if isinstance(r["tgenabled"], bytes) else r["tgenabled"])
        for r in owner.run(
            "SELECT c.relname, t.tgname, t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND NOT t.tgisinternal "
            "ORDER BY 1, 2"
        )
    ]
    return tables, trig


@pytest.fixture(scope="session")
def bp_pg():
    """Container with the migrated database; yields the host port."""
    if shutil.which("docker") is None or _docker("info", check=False).returncode != 0:
        pytest.skip("docker is not available")
    name = f"bp-s2-db-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    _docker(
        "run",
        "-d",
        "--rm",
        "--name",
        name,
        "-e",
        f"POSTGRES_PASSWORD={PW['postgres']}",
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
        deadline = time.time() + 90
        while True:
            try:
                probe = _LOOP.run_until_complete(_connect(port, "bp_owner"))
                _LOOP.run_until_complete(probe.close())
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
            [sys.executable, "-m", "alembic", "-c", str(ROOT / "backend/alembic.ini"), "upgrade", "head"],
            check=True,
            env=env,
            cwd=ROOT / "backend",
        )
        yield port
    finally:
        _docker("rm", "-f", name, check=False)


@pytest.fixture(scope="session")
def migrate_url(bp_pg: int) -> str:
    """The bp_owner URL of the test database (what BP_MIGRATE_DATABASE_URL carries in the compose stack)."""
    return f"postgresql+asyncpg://bp_owner:{PW['bp_owner']}@127.0.0.1:{bp_pg}/{DB}"


@pytest.fixture(scope="session")
def SQLX(bp_pg: int):  # noqa: N802 - QA fixture name
    s = Sqlx(bp_pg)
    s.conn("bp_owner").one("SELECT 1")
    yield s
    s.close()


@pytest.fixture(scope="session")
def _structure(SQLX: Sqlx):  # noqa: N803
    return _tables_and_triggers(SQLX.conn("bp_owner"))


@pytest.fixture
def clean_db(SQLX: Sqlx, _structure):  # noqa: N803
    """BASE restore by the owner (never an app role): triggers off, TRUNCATE, triggers back in their old mode."""
    tables, trig = _structure
    owner = SQLX.conn("bp_owner")
    with_trig = sorted({t for t, _, _ in trig})
    stmts: list[tuple[str, tuple[Any, ...]]] = [
        (f"ALTER TABLE {t} DISABLE TRIGGER USER", ()) for t in with_trig
    ]
    stmts.append(("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE", ()))
    for rel, name, mode in trig:
        stmts.append((f"ALTER TABLE {rel} ENABLE {'ALWAYS ' if mode == 'A' else ''}TRIGGER {name}", ()))
    owner.tx(stmts)
    yield


@pytest.fixture
def bp_owner(SQLX: Sqlx, clean_db) -> Conn:  # noqa: N803
    return SQLX.conn("bp_owner")


@pytest.fixture
def bp_api(SQLX: Sqlx, clean_db) -> Conn:  # noqa: N803
    return SQLX.conn("bp_api")


@pytest.fixture
def bp_orch(SQLX: Sqlx, clean_db) -> Conn:  # noqa: N803
    return SQLX.conn("bp_orch")


@pytest.fixture
def bp_verifier(SQLX: Sqlx, clean_db) -> Conn:  # noqa: N803
    return SQLX.conn("bp_verifier")


def sha(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


@dataclass
class User:
    id: uuid.UUID
    username: str
    role: str


@dataclass
class Sess:
    user: User
    token: bytes
    csrf: bytes
    role: str

    @property
    def token_hash(self) -> bytes:
        return sha(self.token)

    @property
    def csrf_hash(self) -> bytes:
        return sha(self.csrf)


@dataclass
class T:
    """A task driven through the real roles. Every transition uses the role the architecture assigns to it."""

    s: Scenario
    id: uuid.UUID
    profile: str
    user: User
    sess: Sess
    steps: int = 0
    step_ids: list[uuid.UUID] = field(default_factory=list)
    approval: uuid.UUID | None = None
    phash: str = "a" * 64

    # ---- reads
    def row(self) -> asyncpg.Record:
        r = self.s.x.one("bp_owner", "SELECT * FROM tasks WHERE id = $1", self.id)
        assert r is not None
        return r

    @property
    def status(self) -> str:
        return str(self.row()["status"])

    # ---- legitimate edges
    def set_params(self, params: dict[str, Any] | None = None) -> T:
        self.s.x.run(
            "bp_orch",
            "UPDATE tasks SET params = $2, params_schema_version = '1' WHERE id = $1 AND params IS NULL",
            self.id,
            params or SCOPE_CUSTOMER,
        )
        return self

    def to_running(self) -> T:
        self.set_params()
        self.s.x.tx_as(
            "bp_orch",
            [
                (
                    "UPDATE tasks SET status = 'RUNNING', lease_owner = 'orch-1', "
                    "lease_expires_at = now() + interval '5 minutes' WHERE id = $1",
                    (self.id,),
                ),
                self._audit_state("PENDING", "RUNNING", None),
            ],
        )
        return self

    def _audit_state(self, a: str, b: str, code: str | None, actor: str = "system") -> tuple[str, tuple[Any, ...]]:
        return (
            "SELECT audit_append($1, $1, NULL, $2::actor_type, 'task.state_changed', $3::jsonb, NULL)",
            (self.id, actor, {"from": a, "to": b, "reason_code": code, "trigger": "test"}),
        )

    def add_step(self, *, policy: str = "sensitive") -> uuid.UUID:
        self.steps += 1
        r = self.s.x.one(
            "bp_orch",
            "INSERT INTO task_steps (task_id, seq, action_type, action_schema_version, proposed_action, "
            "validation_result, policy_class) VALUES ($1, $2, 'click', '1', '{}'::jsonb, 'valid', $3) RETURNING id",
            self.id,
            self.steps,
            policy,
        )
        assert r is not None
        self.step_ids.append(r["id"])
        return r["id"]

    def to_awaiting(self, *, timeout_s: int = 1800) -> T:
        if self.status == "PENDING":
            self.to_running()
        step = self.add_step()
        self.phash = uuid.uuid4().hex + uuid.uuid4().hex
        self.s.x.tx_as(
            "bp_orch",
            [
                (
                    "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at) "
                    "VALUES ($1, $2, 'sensitive_action', $3, 'create customer', '{}'::jsonb, now() + make_interval(secs => $4))",
                    (self.id, step, self.phash, timeout_s),
                ),
                ("UPDATE task_steps SET state = 'awaiting_approval' WHERE id = $1", (step,)),
                ("UPDATE tasks SET status = 'AWAITING_APPROVAL' WHERE id = $1", (self.id,)),
                self._audit_state("RUNNING", "AWAITING_APPROVAL", None),
            ],
        )
        self.approval = self.s.x.val("bp_owner", "SELECT id FROM approvals WHERE task_id = $1", self.id)
        return self

    def decide(self, decision: str = "approve", *, sess: Sess | None = None, hash_: str | None = None, role: str = "bp_api") -> str:
        se = sess or self.sess
        return str(
            self.s.x.val(
                role,
                "SELECT approval_decide($1, $2, $3, $4, $5, NULL)",
                se.token_hash,
                se.csrf_hash,
                self.approval,
                decision,
                hash_ or self.phash,
            )
        )

    def to_verifying(self) -> T:
        if self.status == "PENDING":
            self.to_running()
        self.s.x.tx_as(
            "bp_orch",
            [
                (
                    "UPDATE tasks SET status = 'VERIFYING', finish_outcome = 'completed' WHERE id = $1",
                    (self.id,),
                ),
                self._audit_state("RUNNING", "VERIFYING", None),
            ],
        )
        return self

    def complete(self, overall: str = "pass", checks: list[dict[str, Any]] | None = None, *, safety: bool = False) -> bool:
        if overall == "fail" and checks is None:
            checks = [{"record": "customer", "check": "exists_unique", "status": "fail"}]
        return bool(
            self.s.x.val(
                "bp_verifier",
                "SELECT verifier_complete($1, $2::verification_overall, $3, $4::jsonb, 'verifier-1', now())",
                self.id,
                overall,
                safety,
                checks if checks is not None else PASS_CHECK,
            )
        )

    def to_succeeded(self) -> T:
        self.to_verifying()
        assert self.complete("pass")
        return self

    def to_failed(self, reason: str = "PLAN_EXHAUSTED") -> T:
        if self.status == "PENDING":
            self.to_running()
        self.s.x.tx_as(
            "bp_orch",
            [
                ("UPDATE tasks SET status = 'FAILED', failure_reason = $2::failure_reason WHERE id = $1", (self.id, reason)),
                self._audit_state("RUNNING", "FAILED", reason),
            ],
        )
        return self

    def to_cancelled(self) -> T:
        # mirrors the API cancel (routers/tasks.py): the state change is a trail fact, so the fixture that
        # stands in for the API must write the same two user events -- a bare UPDATE would leave the task
        # terminal with no terminal edge on the chain (si10 counts exactly those).
        prev = self.status
        self.s.x.tx_as(
            "bp_api",
            [
                ("UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", (self.id,)),
                (
                    "SELECT audit_append($1, $1, NULL, 'user'::actor_type, 'task.cancel_requested', $2::jsonb, NULL)",
                    (self.id, {"from": prev}),
                ),
                self._audit_state(prev, "CANCELLED", None, actor="user"),
            ],
        )
        return self

    def into(self, state: str) -> T:
        {
            "PENDING": lambda: self,
            "RUNNING": self.to_running,
            "AWAITING_APPROVAL": self.to_awaiting,
            "VERIFYING": self.to_verifying,
            "SUCCEEDED": self.to_succeeded,
            "FAILED": self.to_failed,
            "CANCELLED": self.to_cancelled,
        }[state]()
        assert self.status == state
        return self


class Scenario:
    """Factory for users, sessions, profiles and tasks (one active task per profile, so each task gets one)."""

    def __init__(self, x: Sqlx) -> None:
        self.x = x
        self._user: User | None = None
        self._sess: Sess | None = None

    def profile(self) -> str:
        pid = f"prof_{uuid.uuid4().hex[:10]}"
        self.x.run(
            "bp_owner",
            "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path, "
            "default_currency, credential_ref_names, config, config_sha256) "
            "VALUES ($1, 'p', 'http://mock-app:8081', '{/app/}', '/app/login', 'USD', '{a,b}', '{}'::jsonb, $2)",
            pid,
            "0" * 64,
        )
        return pid

    def user(self, role: str = "operator", *, disabled: bool = False) -> User:
        name = f"user_{uuid.uuid4().hex[:8]}"
        r = self.x.one(
            "bp_owner",
            "INSERT INTO users (username, password_hash, role, disabled) "
            "VALUES ($1, 'x-argon2id-placeholder-hash', $2::user_role, $3) RETURNING id",
            name,
            role,
            disabled,
        )
        assert r is not None
        return User(r["id"], name, role)

    def session(self, user: User, *, role: str | None = None) -> Sess:
        se = Sess(user, os.urandom(32), os.urandom(32), role or user.role)
        self.x.run(
            "bp_api",
            "INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at) "
            "VALUES ($1, $2, $3, $4::user_role, now() + interval '30 min', now() + interval '8 hours')",
            se.token_hash,
            se.csrf_hash,
            user.id,
            se.role,
        )
        return se

    @property
    def operator(self) -> User:
        if self._user is None:
            self._user = self.user("operator")
            self._sess = self.session(self._user)
        return self._user

    @property
    def operator_session(self) -> Sess:
        _ = self.operator
        assert self._sess is not None
        return self._sess

    def task(self, *, state: str = "PENDING", limits: dict[str, int] | None = None) -> T:
        pid = self.profile()
        r = self.x.one(
            "bp_api",
            "INSERT INTO tasks (instruction, target_profile, limits, created_by) "
            "VALUES ('create customer Beta Heating', $1, $2::jsonb, $3) RETURNING id",
            pid,
            limits or LIMITS,
            self.operator.id,
        )
        assert r is not None
        t = T(self, r["id"], pid, self.operator, self.operator_session)
        self.x.tx_as(
            "bp_api",
            [
                (
                    "SELECT audit_append($1, $1, NULL, 'user', 'task.created', $2::jsonb, $3)",
                    (t.id, {"target_profile": pid}, self.operator.id),
                )
            ],
        )
        if state != "PENDING":
            t.into(state)
        return t


@pytest.fixture
def scn(SQLX: Sqlx, clean_db) -> Scenario:  # noqa: N803
    return Scenario(SQLX)
