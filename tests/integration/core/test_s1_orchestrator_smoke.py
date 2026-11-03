# ruff: noqa: E501
"""Slice 1 orchestrator + verifier smoke test against a REAL PostgreSQL 16.

A throwaway `postgres:16-alpine` container (roles script + `alembic upgrade head`), an in-test fake browser
worker (HTTP, `contracts.worker_rpc` models) and a fake mock-verify server let the real orchestrator loop
(intake -> scheduler -> run_task -> approval -> fenced dispatch -> execute -> VERIFYING) and the real verifier
run without the real worker or API. Approvals are decided through the DB function `approval_decide` with a
session created by the schema owner. No TC tags (S1 owns 0 TCs). Skipped when docker is unavailable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import uvicorn
from browserpilot.contracts.actions import Click, Fill, Navigate
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.contracts.worker_rpc import (
    CreateContextRequest,
    CreateContextResponse,
    DescribeSubmitRequest,
    DescribeSubmitResponse,
    ExecuteRequest,
    ExecutionResult,
    FindRecordsRequest,
    FindRecordsResponse,
    FoundRecord,
    RecordEffect,
    SubmitField,
    SubmitsInfo,
    SubmitTarget,
)
from browserpilot.orchestrator.main import OrchestratorService
from browserpilot.orchestrator.settings import OrchestratorSettings
from browserpilot.verifier.main import VerifierService
from browserpilot.verifier.settings import VerifierSettings
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import SecretStr

pytestmark = [pytest.mark.int]

ROOT = Path(__file__).resolve().parents[3]
PW = {"bp_owner": "ow-pw", "bp_api": "api-pw", "bp_orch": "orch-pw", "bp_verifier": "ver-pw"}
DB = "browserpilot"
IMAGE = "postgres:16-alpine"
WORKER_TOKEN = "worker-rpc-test-token"
VERIFY_KEY = "verify-api-test-key"
PROFILE = "mock_business_app"
LIMITS = {
    "max_steps": 40,
    "max_wall_clock_seconds": 600,
    "max_consecutive_failures": 3,
    "approval_timeout_seconds": 1800,
}


# --------------------------------------------------------------------------- postgres container


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


@pytest.fixture(scope="module")
def pg_port():
    if shutil.which("docker") is None or _docker("info", check=False).returncode != 0:
        pytest.skip("docker is not available")
    name = f"bp-s1-orch-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    _docker(
        "run", "-d", "--rm", "--name", name,
        "-e", "POSTGRES_PASSWORD=bootstrap-pw",
        "-e", f"POSTGRES_DB={DB}",
        "-e", f"POSTGRES_BP_OWNER_PASSWORD={PW['bp_owner']}",
        "-e", f"POSTGRES_BP_API_PASSWORD={PW['bp_api']}",
        "-e", f"POSTGRES_BP_ORCH_PASSWORD={PW['bp_orch']}",
        "-e", f"POSTGRES_BP_VERIFIER_PASSWORD={PW['bp_verifier']}",
        "-v", f"{ROOT / 'infra/postgres/init'}:/docker-entrypoint-initdb.d:ro",
        "-p", "127.0.0.1::5432",
        IMAGE,
    )  # fmt: skip
    try:
        port = int(_docker("port", name, "5432/tcp").stdout.split(":")[-1])
        deadline = time.time() + 90
        while True:
            try:
                asyncio.run(_connect("bp_owner", port).__aenter__())  # noqa: PLC2701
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
            check=True, env=env, cwd=ROOT / "backend",
        )  # fmt: skip
        yield port
    finally:
        _docker("rm", "-f", name, check=False)


class _connect:
    """Tiny async context manager: one asyncpg connection as a given role."""

    def __init__(self, role: str, port: int) -> None:
        self._args = {
            "host": "127.0.0.1",
            "port": port,
            "user": role,
            "password": PW[role],
            "database": DB,
        }
        self._conn: asyncpg.Connection | None = None

    async def __aenter__(self) -> asyncpg.Connection:
        self._conn = await asyncpg.connect(**self._args)
        return self._conn

    async def __aexit__(self, *_exc: object) -> None:
        if self._conn is not None:
            await self._conn.close()


async def q(port: int, role: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async with _connect(role, port) as c:
        return await c.fetch(sql, *args)


async def wait_for(
    cond: Callable[[], Awaitable[Any]], what: str, timeout: float = 45.0, every: float = 0.2
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = await cond()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for: {what}")
        await asyncio.sleep(every)


# --------------------------------------------------------------------------- fake worker


def _node_input(
    ref: str, name: str, *, credential: bool, form: str, itype: str = "text"
) -> dict[str, Any]:
    return {
        "kind": "input", "ref": ref, "input_type": itype, "name": name, "value": None,
        "placeholder": None, "checked": None, "required": True, "disabled": False,
        "credential": credential, "form_id": form,
    }  # fmt: skip


class FakeWorker:
    """Implements the worker RPC contract just far enough for the tracer script."""

    def __init__(self) -> None:
        self.page = "login"
        self.seq = 0
        self.nodes: list[dict[str, Any]] = []
        self.creds: set[str] = set()
        self.form_name = ""
        self.customers: list[dict[str, str]] = []
        self.executed: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.contexts: list[str] = []
        self.auth_failures = 0
        self.app = self._build_app()

    # -- snapshots
    def snapshot(self) -> SanitizedSnapshot:
        self.seq += 1
        s = self.seq
        nodes: list[dict[str, Any]] = []
        path, title = "/app/login", "Log in"
        if self.page == "login":
            nodes = [
                _node_input(f"s{s}e1", "Username", credential=True, form="f1"),
                _node_input(f"s{s}e2", "Password", credential=True, form="f1", itype="password"),
                {"kind": "button", "ref": f"s{s}e3", "name": "Log in", "disabled": False,
                 "submits": {"form_id": "f1", "method": "POST", "action_path": "/app/login"}},
            ]  # fmt: skip
        elif self.page == "home":
            path, title = "/app/", "Home"
            nodes = [
                {"kind": "heading", "level": 1, "text": "Home"},
                {
                    "kind": "link",
                    "ref": f"s{s}e1",
                    "name": "New customer",
                    "href_path": "/app/customers/new",
                },
            ]
        elif self.page == "new":
            path, title = "/app/customers/new", "New customer"
            nodes = [
                {"kind": "heading", "level": 1, "text": "New customer"},
                _node_input(f"s{s}e1", "Name", credential=False, form="f2"),
                _node_input(f"s{s}e2", "Email", credential=False, form="f2", itype="email") | {"required": False},
                {"kind": "button", "ref": f"s{s}e3", "name": "Create customer", "disabled": False,
                 "submits": {"form_id": "f2", "method": "POST", "action_path": "/app/customers/new"}},
            ]  # fmt: skip
        else:
            path, title = "/app/customers/7", "Customer 7"
            nodes = [{"kind": "heading", "level": 1, "text": "Customer 7"}]
        self.nodes = nodes
        return SanitizedSnapshot.model_validate(
            {
                "schema_version": "1", "snapshot_seq": s, "untrusted_content": True,
                "page": {"path": path, "query": None, "title": title},
                "nodes": nodes, "truncated": False, "redactions": {"count": 0},
            }
        )  # fmt: skip

    def _node(self, ref: str) -> dict[str, Any] | None:
        return next((n for n in self.nodes if n.get("ref") == ref), None)

    # -- app
    def _build_app(self) -> FastAPI:
        app = FastAPI()

        def auth(authorization: str | None) -> None:
            if authorization != f"Bearer {WORKER_TOKEN}":
                self.auth_failures += 1
                raise HTTPException(status_code=401, detail="bad token")

        @app.get("/v1/contexts")
        async def list_contexts(
            authorization: str | None = Header(default=None),
        ) -> list[dict[str, Any]]:
            auth(authorization)
            return []

        @app.post("/v1/contexts")
        async def create(
            request: Request, authorization: str | None = Header(default=None)
        ) -> Any:
            auth(authorization)
            req = CreateContextRequest.model_validate_json(await request.body())
            self.contexts.append(req.task_id)
            self.page, self.creds, self.form_name = "login", set(), ""
            # full RPC shape, redactions included (the response annotation must not coerce them away)
            return json.loads(CreateContextResponse(context_id=f"ctx-{req.task_id}").model_dump_json())

        @app.delete("/v1/contexts/{task_id}")
        async def delete(
            task_id: str, authorization: str | None = Header(default=None)
        ) -> Response:
            auth(authorization)
            self.deleted.append(task_id)
            return Response(status_code=204)

        @app.post("/v1/contexts/{task_id}/keepalive")
        async def keepalive(
            task_id: str, authorization: str | None = Header(default=None)
        ) -> Response:
            auth(authorization)
            return Response(status_code=204)

        @app.post("/v1/contexts/{task_id}/snapshot")
        async def snapshot(task_id: str, authorization: str | None = Header(default=None)) -> Any:
            auth(authorization)
            return json.loads(self.snapshot().model_dump_json())

        @app.post("/v1/contexts/{task_id}/find_records")
        async def find_records(
            task_id: str, request: Request, authorization: str | None = Header(default=None)
        ) -> Any:
            auth(authorization)
            req = FindRecordsRequest.model_validate_json(await request.body())
            # FoundRecord-shaped matches only (closed contract: extra keys would fail orchestrator validation)
            matches = [
                FoundRecord(id=c["id"], name=c["name"], email=c["email"] or None)
                for c in self.customers
                if c["name"].casefold() == req.name_normalized.casefold()
            ]
            return json.loads(FindRecordsResponse(count=len(matches), matches=matches).model_dump_json())

        @app.post("/v1/contexts/{task_id}/describe_submit")
        async def describe(
            task_id: str, request: Request, authorization: str | None = Header(default=None)
        ) -> Any:
            auth(authorization)
            req = DescribeSubmitRequest.model_validate_json(await request.body())
            node = self._node(req.ref)
            if node is None or node.get("kind") != "button":
                raise HTTPException(status_code=422, detail="not a submit button")
            resp = DescribeSubmitResponse(
                form_id="f2",
                target=SubmitTarget(
                    ref=req.ref, role="button", name=node["name"], form_id="f2",
                    submits=SubmitsInfo(method="POST", action_path="/app/customers/new"),
                ),
                fields=[
                    SubmitField(name="name", label="Name", type="text", hidden=False, value=self.form_name),
                    SubmitField(name="email", label="Email", type="email", hidden=False, value=""),
                    SubmitField(name="csrf_token", label="csrf_token", type="hidden", hidden=True, value=None, present=True),
                ],
            )  # fmt: skip
            return json.loads(resp.model_dump_json())

        @app.post("/v1/contexts/{task_id}/execute")
        async def execute(
            task_id: str, request: Request, authorization: str | None = Header(default=None)
        ) -> Any:
            auth(authorization)
            req = ExecuteRequest.model_validate_json(await request.body())
            return json.loads(self._execute(req).model_dump_json())

        return app

    def _result(self, status: str = "succeeded", **kw: Any) -> ExecutionResult:
        snap = self.snapshot()
        return ExecutionResult(status=status, observed_url_path=snap.page.path, snapshot=snap, **kw)  # type: ignore[arg-type]

    def _execute(self, req: ExecuteRequest) -> ExecutionResult:
        action = req.action
        entry: dict[str, Any] = {"type": action.type, "hash": req.expected_form_hash}
        self.executed.append(entry)
        if isinstance(action, Navigate):
            self.page = "new" if action.url.endswith("/app/customers/new") else self.page
            return self._result()
        node = self._node(action.target) if isinstance(action, Click | Fill) else None
        if node is None:
            return self._result(
                "failed", error_class="element_not_found", error_message="stale ref"
            )
        entry["name"] = node.get("name")
        if isinstance(action, Fill):
            if node["credential"]:
                assert (
                    action.value_ref is not None and action.text is None
                )  # secrets only by reference
                self.creds.add(action.value_ref)
            else:
                self.form_name = action.text or ""
            return self._result()
        if node["name"] == "Log in":
            assert self.creds == {"mock_app_username", "mock_app_password"}
            self.page = "home"
            return self._result()
        assert node["name"] == "Create customer"
        assert req.expected_form_hash is not None and len(req.expected_form_hash) == 64
        self.customers.append(
            {
                "id": "7",
                "name": self.form_name,
                "email": "",
                "created_at": datetime.now(UTC).isoformat(),
            }
        )
        self.page = "detail"
        return self._result(record_effect=RecordEffect(kind="customer", id="7"))

    # -- test helpers
    def created_customers(self) -> int:
        return len(self.customers)


def fake_verify_app(worker: FakeWorker) -> FastAPI:
    app = FastAPI()

    @app.get("/verify/v1/customers")
    async def customers(name: str, authorization: str | None = Header(default=None)) -> Any:
        if authorization != f"Bearer {VERIFY_KEY}":
            raise HTTPException(status_code=401, detail="invalid_api_key")
        rows = [
            c
            for c in worker.customers
            if " ".join(c["name"].split()).casefold() == " ".join(name.split()).casefold()
        ]
        return {"count": len(rows), "matches": rows}

    return app


class Served:
    def __init__(self, app: FastAPI) -> None:
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Served:
        self._task = asyncio.create_task(self.server.serve(sockets=[self._sock]))
        while not self.server.started:
            await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.server.should_exit = True
        if self._task is not None:
            await self._task

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


# --------------------------------------------------------------------------- harness


class Harness:
    def __init__(self, port: int) -> None:
        self.port = port
        self.token = os.urandom(32)
        self.csrf = os.urandom(32)

    async def setup_user_and_profile(self) -> uuid.UUID:
        await q(
            self.port, "bp_owner",
            """INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path,
               default_currency, credential_ref_names, config, config_sha256)
               VALUES ($1,'Mock business app','http://mock-app:8081','{/app/}','/app/login','USD',
                       '{mock_app_username,mock_app_password}','{}'::jsonb,$2) ON CONFLICT (id) DO NOTHING""",
            PROFILE, "0" * 64,
        )  # fmt: skip
        user = (
            await q(
                self.port,
                "bp_owner",
                """INSERT INTO users (username, password_hash, role)
                   VALUES ($1,'x-argon2id-placeholder-hash','operator') RETURNING id""",
                f"op_{uuid.uuid4().hex[:8]}",
            )
        )[0]["id"]
        await q(
            self.port, "bp_owner",
            """INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at)
               VALUES ($1,$2,$3,'operator', now() + interval '30 min', now() + interval '8 hours')""",
            hashlib.sha256(self.token).digest(), hashlib.sha256(self.csrf).digest(), user,
        )  # fmt: skip
        return user

    async def create_task(self, user: uuid.UUID, instruction: str) -> uuid.UUID:
        async with _connect("bp_api", self.port) as c, c.transaction():
            task = (
                await c.fetchrow(
                    "INSERT INTO tasks (instruction, target_profile, limits, created_by) "
                    "VALUES ($1,$2,$3::jsonb,$4) RETURNING id",
                    instruction, PROFILE, json.dumps(LIMITS), user,
                )
            )["id"]  # fmt: skip
            await c.fetchval(
                "SELECT audit_append($1,$1,NULL,'user','task.created','{\"target_profile\":\"x\"}'::jsonb,$2)",
                task, user,
            )  # fmt: skip
        return task

    async def status(self, task: uuid.UUID) -> tuple[str, str | None]:
        row = (
            await q(
                self.port,
                "bp_owner",
                "SELECT status::text, failure_reason::text FROM tasks WHERE id=$1",
                task,
            )
        )[0]
        return row[0], row[1]

    async def pending_approval(self, task: uuid.UUID) -> asyncpg.Record | None:
        rows = await q(
            self.port, "bp_owner",
            "SELECT id, action_payload_hash FROM approvals WHERE task_id=$1 AND status='pending'", task,
        )  # fmt: skip
        return rows[0] if rows else None

    async def decide(self, approval: asyncpg.Record, decision: str) -> str:
        # B1 anti-forgery: leaving 'pending' requires the definer context, i.e. a NON-owner caller.
        # bp_api is the only role with EXECUTE (mirrors the real operator API path).
        rows = await q(
            self.port, "bp_api",
            "SELECT approval_decide($1,$2,$3,$4,$5,NULL)",
            hashlib.sha256(self.token).digest(), hashlib.sha256(self.csrf).digest(),
            approval["id"], decision, approval["action_payload_hash"],
        )  # fmt: skip
        return str(rows[0][0])

    def orch_settings(self, worker_url: str) -> OrchestratorSettings:
        return OrchestratorSettings(
            database_url=SecretStr(f"postgresql+asyncpg://bp_orch:{PW['bp_orch']}@127.0.0.1:{self.port}/{DB}"),
            worker_url=worker_url,
            worker_rpc_token=SecretStr(WORKER_TOKEN),
            provider="scripted",
            script_path=str(ROOT / "tests/fixtures/scripts/tracer_customer.json"),
            profiles_file=str(ROOT / "config/profiles.yaml"),
            profile_host_allowlist="mock-app",
            poll_seconds=0.2, heartbeat_seconds=2.0, status_seconds=1.0, sweeper_seconds=1.0,
            janitor_seconds=60.0, keepalive_seconds=60.0, gateway_backoff_base_seconds=0.0,
        )  # fmt: skip

    def verifier_settings(self, verify_url: str) -> VerifierSettings:
        return VerifierSettings(
            database_url=SecretStr(f"postgresql+asyncpg://bp_verifier:{PW['bp_verifier']}@127.0.0.1:{self.port}/{DB}"),
            api_key=SecretStr(VERIFY_KEY),
            mock_verify_url=verify_url,
            freshness_skew_seconds=60.0,  # the container clock may drift from the host clock
            poll_seconds=0.2, heartbeat_seconds=2.0, read_retry_seconds=0.2,
        )  # fmt: skip

    async def audit_ok(self, task: uuid.UUID) -> tuple[bool, int]:
        row = (
            await q(self.port, "bp_owner", "SELECT ok, events FROM audit_verify_chain($1)", task)
        )[0]
        return bool(row["ok"]), int(row["events"])

    async def event_types(self, task: uuid.UUID) -> list[str]:
        rows = await q(
            self.port,
            "bp_owner",
            "SELECT event_type::text FROM audit_events WHERE task_id=$1 ORDER BY seq",
            task,
        )
        return [r[0] for r in rows]


async def _run_stack(
    h: Harness,
    worker: FakeWorker,
    scenario: Callable[[uuid.UUID, Harness], Awaitable[None]],
    instruction: str,
) -> uuid.UUID:
    user = await h.setup_user_and_profile()
    task = await h.create_task(user, instruction)
    async with Served(worker.app) as w, Served(fake_verify_app(worker)) as v:
        orch = OrchestratorService(h.orch_settings(w.url))
        ver = VerifierService(h.verifier_settings(v.url))
        await orch.start()
        await ver.start()
        try:
            await scenario(task, h)
        finally:
            await orch.stop()
            await ver.stop()
    return task


# --------------------------------------------------------------------------- tests


async def test_customer_scope_approve_reaches_succeeded_via_verifier(pg_port: int) -> None:
    h = Harness(pg_port)
    worker = FakeWorker()

    async def scenario(task: uuid.UUID, h: Harness) -> None:
        approval = await wait_for(lambda: h.pending_approval(task), "pending approval")
        # approval row is born pending BEFORE the status moved; the task is awaiting the decision
        assert (await h.status(task))[0] == "AWAITING_APPROVAL"
        assert worker.created_customers() == 0
        assert await h.decide(approval, "approve") == "approved"
        await wait_for(lambda: _terminal(h, task), "terminal task status")

    async def _terminal(h: Harness, task: uuid.UUID) -> bool:
        return (await h.status(task))[0] in ("SUCCEEDED", "FAILED", "CANCELLED")

    task = await _run_stack(h, worker, scenario, "Create customer Beta Heating")

    assert await h.status(task) == ("SUCCEEDED", None)
    report = (
        await q(
            pg_port,
            "bp_owner",
            "SELECT overall::text, checks, safety_violation FROM verification_reports WHERE task_id=$1",
            task,
        )
    )[0]
    assert report["overall"] == "pass" and report["safety_violation"] is False
    checks = {c["check"]: c["status"] for c in json.loads(report["checks"])}
    assert checks == {
        "exists_unique": "pass",
        "id_matches_created": "pass",
        "created_in_window": "pass",
        "no_out_of_scope_records": "pass",
    }

    # exactly one create click, with an expected form hash; every other action carried none
    clicks = [e for e in worker.executed if e.get("name") == "Create customer"]
    assert len(clicks) == 1 and len(clicks[0]["hash"]) == 64
    assert [e["type"] for e in worker.executed] == [
        "fill",
        "fill",
        "click",
        "navigate",
        "fill",
        "click",
    ]
    assert all(e["hash"] is None for e in worker.executed if e.get("name") != "Create customer")
    assert worker.auth_failures == 0 and worker.deleted == [str(task)]

    row = (
        await q(
            pg_port,
            "bp_owner",
            "SELECT step_count, plan_state, finish_outcome, params FROM tasks WHERE id=$1",
            task,
        )
    )[0]
    assert row["step_count"] == 7 and row["finish_outcome"] == "completed"
    assert json.loads(row["plan_state"])["find_customer"] == {"count": 0, "customer_id": None}
    assert json.loads(row["params"])["customer"]["name_normalized"] == "beta heating"
    approval_row = (
        await q(
            pg_port,
            "bp_owner",
            "SELECT status::text, consumed_at FROM approvals WHERE task_id=$1",
            task,
        )
    )[0]
    assert approval_row["status"] == "approved" and approval_row["consumed_at"] is not None
    rec = (
        await q(
            pg_port, "bp_owner", "SELECT kind, record_id FROM task_records WHERE task_id=$1", task
        )
    )[0]
    assert (rec["kind"], rec["record_id"]) == ("customer", "7")
    calls = await q(
        pg_port, "bp_owner", "SELECT outcome, purpose::text FROM model_calls WHERE task_id=$1", task
    )
    assert sorted(c["outcome"] for c in calls) == ["extraction", *["step"] * 7]

    types = await h.event_types(task)
    for expected in (
        "task.created", "task.params_extracted", "model.called", "action.proposed", "action.validated",
        "system.find_customer", "approval.requested", "approval.decided", "action.dispatched",
        "action.executed", "verification.completed",
    ):  # fmt: skip
        assert expected in types, expected
    ok, events = await h.audit_ok(task)
    assert ok and events == len(types)
    orch_status = (
        await q(pg_port, "bp_owner", "SELECT provider, worker_ok FROM orchestrator_status")
    )[0]
    assert orch_status["provider"] == "scripted"


async def test_customer_scope_reject_fails_with_approval_rejected(pg_port: int) -> None:
    h = Harness(pg_port)
    worker = FakeWorker()

    async def scenario(task: uuid.UUID, h: Harness) -> None:
        approval = await wait_for(lambda: h.pending_approval(task), "pending approval")
        assert await h.decide(approval, "reject") == "rejected"
        await wait_for(lambda: _deleted(task), "worker context deleted")

    async def _deleted(task: uuid.UUID) -> bool:
        return str(task) in worker.deleted

    task = await _run_stack(h, worker, scenario, "Create customer Beta Heating")

    assert await h.status(task) == ("FAILED", "APPROVAL_REJECTED")
    assert worker.created_customers() == 0
    assert [e.get("name") for e in worker.executed].count("Create customer") == 0
    assert (
        await q(
            pg_port, "bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id=$1", task
        )
    )[0][0] == 0
    assert (
        await q(pg_port, "bp_owner", "SELECT count(*) FROM task_records WHERE task_id=$1", task)
    )[0][0] == 0
    appr = (
        await q(
            pg_port,
            "bp_owner",
            "SELECT status::text, consumed_at FROM approvals WHERE task_id=$1",
            task,
        )
    )[0]
    assert appr["status"] == "rejected" and appr["consumed_at"] is None
    ok, _events = await h.audit_ok(task)
    assert ok
