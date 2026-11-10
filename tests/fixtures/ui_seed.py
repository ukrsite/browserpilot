# ruff: noqa: E501, S608
"""UI seed tool (plan S8): deterministic DB state for the Playwright specs, owner role.

``uv run python -m tests.fixtures.ui_seed <state>`` truncates the BrowserPilot tables and writes the named
state with row-level SQL that only ever crosses the task/approval state machine along legal edges:
transitions by ``UPDATE`` the ``tasks_guard`` accepts (tasks INSERT fresh-PENDING per the insert guard,
params land via the later UPDATE the guard's set-once rule allows), decisions through the production
SECURITY DEFINER functions (``approval_decide`` as bp_api on a synthetic operator session,
``approval_expire`` as bp_orch after a backwards clock shift, ``approval_cancel_pending`` as bp_orch,
``verifier_complete`` as bp_verifier) and every audit row through ``audit_write`` (the hash chain stays
intact, so ``bp-admin verify-audit-chain`` keeps passing).

Seeded "live" rows are inert for the running stack: display PENDING rows carry ``params`` (intake claims
only params-less rows) and sit on the DB-only ``ui_parked`` profile the scheduler never queries; seeded
VERIFYING rows carry an immortal ``verify_lease_*`` (claim_verifying skips leased rows); pending
approvals expire in the future (the sweeper never fires). While rows are being written the orchestrator
and verifier are SIGKILLed and started again afterwards — multi-statement seeds have unguarded windows
between the fresh-PENDING INSERT and the params UPDATE that the live intake loop would otherwise claim.

Subcommands: ``clock-shift`` (the S4 CLK contract, backwards only), ``kill``/``restart`` (S4 KILL),
``script <name> [--sleep N]`` (force-recreate the orchestrator on a variant of a fixture script — the
SP:* mechanism), ``cancel-live`` (teardown guard: cancel every non-terminal task and wait for the
profile's active slot to free — the playwright port of ``runner.cancel_live``), ``fault``/
``fault-clear`` (mock-app test faults — MA:*) and ``mock-reset`` (wipe the TARGET APP database to
its migration baseline — a state seed resets the backend only; the mock app is a separate DB, so
specs that drive a scripted create reset the target app explicitly). A JSON document with the
seeded ids goes to stdout so specs can address rows without scraping.

Synthetic data only; secret material appears only as ``[secret:<ref>]`` indirections — names, never values.
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import secrets
import select
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from tests.fixtures.plugins.base import (
    _RESET_STATEMENTS,
    _ROLES,
    DB_NAME,
    PROFILE_ID,
    ROOT,
    SCRIPTS_DIR,
    SqlxError,
    Stack,
    _ensure_users,
    _profile_statement,
    _sqlx_run,
    _to_dollar,
)

PARK_PROFILE = "ui_parked"
PARK_PROFILE2 = "ui_parked2"
OLIVIA = "olivia"
RITA = "rita"
NOW = datetime.now(UTC).isoformat()
PARK_LEASE = "ui_seed:parked"

LIMITS = {
    "max_steps": 40,
    "max_wall_clock_seconds": 900,
    "max_consecutive_failures": 3,
    "approval_timeout_seconds": 300,
}
PARAMS: dict[str, Any] = {
    "scope": "invoice",
    "customer": {
        "name": "Beta Heating Ltd",
        "name_normalized": "beta heating ltd",
        "email": "dispatch@beta-heating.example.test",
    },
    "job": {"description": "Annual boiler service", "date": None},
    "invoice": {"amount": "450.00", "currency": "USD"},
}

_STACK: Stack | None = None


def _stack() -> Stack:
    global _STACK
    if _STACK is None:
        # S9: the frontend service is in docker-compose.yml itself (the S8 ui overlay is gone),
        # so the default Stack file list already covers every service ui_seed touches.
        _STACK = Stack()
    return _STACK


# ── persistent SQL session ───────────────────────────────────────────────────
# base._sqlx_run spawns one `docker compose exec` subprocess per SQL statement (~1.5 s each); a heavy
# seed like fr48_all measured 169 s that way and blows the 120 s Playwright per-test budget. Within one
# ui_seed process we instead keep ONE container-side Python REPL alive and stream JSON-line requests to
# it; each request runs exactly one statement in its own transaction, matching _sqlx_run semantics.
_SESSION_HELPER = r"""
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
    conns = {}
    loop = asyncio.get_event_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            rid = req["req"]
        except Exception as exc:
            print(json.dumps({"req": None, "fatal": f"bad request: {exc}"}), flush=True)
            continue
        try:
            dsn = req["dsn"]
            conn = conns.get(dsn)
            if conn is None:
                conn = await asyncpg.connect(dsn, timeout=15)
                for t in ("jsonb", "json"):
                    await conn.set_type_codec(t, encoder=str, decoder=json.loads, schema="pg_catalog")
                conns[dsn] = conn
            async with conn.transaction():
                st = await conn.prepare(req["sql"])
                args = [conv(p, t) for p, t in zip(req.get("params", []), st.get_parameters())]
                if st.get_attributes():
                    out = [dict(r) for r in await st.fetch(*args)]
                else:
                    await conn.execute(req["sql"], *args)
                    out = []
            print(json.dumps({"req": rid, "rows": out}, default=enc), flush=True)
        except asyncpg.PostgresError as exc:
            print(json.dumps({"req": rid, "error": {"sqlstate": exc.sqlstate, "message": str(exc)}}), flush=True)
        except Exception as exc:
            print(json.dumps({"req": rid, "fatal": f"{type(exc).__name__}: {exc}"}), flush=True)
    for conn in conns.values():
        await conn.close()

asyncio.run(main())
"""


class _SqlSession:
    """Host half of the persistent SQL session; lazy, self-healing, closed at interpreter exit."""

    def __init__(self, stack: Stack) -> None:
        self._stack = stack
        self._proc: subprocess.Popen[bytes] | None = None
        self._rbuf = b""
        self._n = 0
        atexit.register(self.close)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()  # EOF lets the helper close its connections and exit
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    def _ensure(self) -> subprocess.Popen[bytes]:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self.close()
            proc = subprocess.Popen(
                [*self._stack.base, "exec", "-T", "api", "python", "-u", "-c", _SESSION_HELPER],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT,
            )
            self._proc = proc
            self._rbuf = b""
        return proc

    def _read_line(self) -> str:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        while b"\n" not in self._rbuf:
            ready, _, _ = select.select([proc.stdout], [], [], 120.0)
            if not ready:
                raise RuntimeError(f"SQL session timed out after 120s on request {self._n}")
            chunk = os.read(proc.stdout.fileno(), 1 << 16)
            if not chunk:
                raise RuntimeError("SQL session process exited")
            self._rbuf += chunk
        line, self._rbuf = self._rbuf.split(b"\n", 1)
        return line.decode()

    def query(self, role: str, stmt: tuple[str, list[Any]]) -> list[dict[str, Any]]:
        sql, params = stmt
        user, pw_key = _ROLES[role]
        dsn = f"postgresql://{user}:{self._stack.env[pw_key]}@postgres:5432/{DB_NAME}"
        self._n += 1
        rid = self._n
        payload = json.dumps({"req": rid, "dsn": dsn, "sql": sql, "params": params}) + "\n"
        for _attempt in (0, 1):
            proc = self._ensure()
            try:
                assert proc.stdin is not None
                proc.stdin.write(payload.encode())
                proc.stdin.flush()
                break
            except BrokenPipeError:
                self.close()
        else:
            raise RuntimeError("SQL session: cannot reach the api container")
        res: dict[str, Any] | None = None
        while res is None:
            try:
                parsed = json.loads(self._read_line())
            except ValueError:
                continue  # stray stdout (compose notices, tracebacks) — responses always carry "req"
            if parsed.get("req") == rid:
                res = parsed
        assert res is not None
        if "error" in res:
            raise SqlxError(res["error"]["sqlstate"], res["error"]["message"])
        if "fatal" in res:
            raise RuntimeError(res["fatal"])
        return res["rows"]


_SESSION: _SqlSession | None = None


def _session() -> _SqlSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = _SqlSession(_stack())
    return _SESSION


def owner(sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    return _session().query("owner", _to_dollar(sql, params))


def as_role(role: str, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    return _session().query(role, _to_dollar(sql, params))


def uid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- canonical payload hashing --

def hashed_form(
    task_id: str,
    step_id: str,
    *,
    kind: str = "sensitive_action",
    action: dict[str, Any],
    page: str | None,
    fields: list[dict[str, Any]],
    record_kind: str = "invoice",
    profile: str = PROFILE_ID,
) -> dict[str, Any]:
    """The hashed payload structure — the shape ``domain.approval_payload`` stores in ``approvals.payload``."""
    return {
        "v": 1,
        "task_id": task_id,
        "step_id": step_id,
        "approval_kind": kind,
        "action": action,
        "page": {"path": page},
        "fields": fields,
        "record_kind": record_kind,
        "profile": {"id": profile, "currency_default": "USD"},
    }


def payload_hash(hashed: dict[str, Any]) -> str:
    """SHA-256 of the RFC 8785 canonicalisation — the same function the product hashes with."""
    from browserpilot.domain.approval_payload import canonical_json

    return hashlib.sha256(canonical_json(hashed)).hexdigest()


def field(
    name: str,
    label: str,
    value: str | None,
    *,
    ftype: str = "text",
    hidden: bool = False,
    present: bool = False,
) -> dict[str, Any]:
    d: dict[str, Any] = {"name": name, "label": label, "type": ftype, "hidden": hidden, "value": value}
    if present:
        d["present"] = True
    return d


def digest(*parts: Any) -> str:
    """Deterministic 64-hex filler (demo mismatch hashes)."""
    return hashlib.sha256("".join(str(p) for p in parts).encode()).hexdigest()


# ------------------------------------------------------------------ structural primitives --

def _pause_loops() -> None:
    """SIGKILL the two consuming loops for the duration of the seed (ports survive kill+start)."""
    for svc in ("orchestrator", "verifier"):
        _stack().run("kill", svc, check=False)


def _resume_loops() -> None:
    from tests.fixtures.plugins.kill import Kill

    k = Kill(_stack())
    for svc in ("orchestrator", "verifier"):
        k.start(svc)
        k.wait_running(svc)


def _reset() -> None:
    stack = _stack()
    _sqlx_run(stack, "owner", _RESET_STATEMENTS)
    _sqlx_run(stack, "owner", [_profile_statement()])
    _ensure_users(stack)
    # parked profiles: DB rows (display + FK targets), never in config/profiles.yaml, so no loop claims
    # their tasks — and because tasks_one_active_per_profile is per profile, they let several display
    # rows stay active at once, which the live profile (mock_business_app) cannot.
    _park_profile(PARK_PROFILE, "Parked (UI seed)")
    _park_profile(PARK_PROFILE2, "Parked 2 (UI seed)")


def _park_profile(pid: str, label: str) -> None:
    owner(
        "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path, "
        "default_currency, credential_ref_names, config, config_sha256) "
        "SELECT %s, %s, origin, allowed_path_prefixes, login_path, default_currency, "
        "credential_ref_names, config, config_sha256 FROM browser_profiles WHERE id = %s "
        "ON CONFLICT (id) DO UPDATE SET display_name = EXCLUDED.display_name, updated_at = now()",
        [pid, label, PROFILE_ID],
    )


def audit(
    task_id: str,
    etype: str,
    actor: str,
    payload: dict[str, Any],
    *,
    step_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """One audit event through the production write function (the hash chain stays valid)."""
    owner(
        "SELECT public.audit_write(%s::uuid, %s::uuid, %s::uuid, %s::actor_type, "
        "%s::audit_event_type, %s::jsonb, %s::uuid)",
        [task_id, task_id, step_id, actor, etype, payload, user_id],
    )


def user_id_of(username: str) -> str:
    return str(owner("SELECT id FROM users WHERE username = %s", [username])[0]["id"])


_EDGE = {
    ("PENDING", "RUNNING"),
    ("PENDING", "FAILED"),
    ("PENDING", "CANCELLED"),
    ("RUNNING", "AWAITING_APPROVAL"),
    ("RUNNING", "VERIFYING"),
    ("RUNNING", "FAILED"),
    ("RUNNING", "CANCELLED"),
    ("AWAITING_APPROVAL", "RUNNING"),
    ("AWAITING_APPROVAL", "FAILED"),
    ("AWAITING_APPROVAL", "CANCELLED"),
    ("VERIFYING", "SUCCEEDED"),
    ("VERIFYING", "FAILED"),
    ("VERIFYING", "CANCELLED"),
}
_CASTS = {
    "failure_reason": "::failure_reason",
    "params": "::jsonb",
    "created_records": "::jsonb",
    "needs_operator_review": "::boolean",
}


def _move(task_id: str, to: str, via: str, **fields: Any) -> None:
    """Owner UPDATE along one legal edge (the guard stamps started/finished/verifying timestamps itself)."""
    assert (via, to) in _EDGE, f"illegal seed edge {via} -> {to}"
    sets = ["status = %s::task_status"] + [f"{k} = %s{_CASTS.get(k, '')}" for k in fields]
    args: list[Any] = [to, *fields.values()]
    if to == "RUNNING":
        # park the run lease: the live orchestrator (re)started by state() never claims a seeded display
        # row, and the S7b janitor cannot fail it (lease far in the future)
        sets.append("lease_owner = %s, lease_expires_at = now() + interval '100 years'")
        args.append(PARK_LEASE)
    rows = owner(
        f"UPDATE tasks SET {', '.join(sets)} WHERE id = %s::uuid AND status = %s::task_status RETURNING id",
        [*args, task_id, via],
    )
    if not rows:
        raise RuntimeError(f"task {task_id} was not in state {via} (wanted edge {via} -> {to})")
    extra = {"reason_code": fields["failure_reason"]} if fields.get("failure_reason") else {}
    audit(task_id, "task.state_changed", "system", {"from": via, "to": to, **extra})


def new_task(
    *,
    instruction: str,
    profile: str = PROFILE_ID,
    params: dict[str, Any] | None = None,
    summary: str | None = None,
    created_by: str = OLIVIA,
) -> str:
    """A fresh PENDING row (insert guard: nothing but the identity), then params via the legal UPDATE."""
    tid = uid()
    owner(
        "INSERT INTO tasks (id, instruction, target_profile, status, limits, created_by) "
        "VALUES (%s::uuid, %s, %s, 'PENDING', %s, %s::uuid)",
        [tid, instruction, profile, LIMITS, user_id_of(created_by)],
    )
    audit(tid, "task.created", "user", {"instruction": instruction[:200], "profile": profile},
          user_id=user_id_of(created_by))
    if params is not None:
        owner("UPDATE tasks SET params = %s::jsonb, params_schema_version = '1' WHERE id = %s::uuid",
              [params, tid])
        audit(tid, "task.params_extracted", "system", {"scope": params.get("scope")})
    if summary is not None:
        owner("UPDATE tasks SET summary_display = %s WHERE id = %s::uuid", [summary[:1000], tid])
    return tid


def add_step(
    task_id: str,
    seq: int,
    *,
    action_type: str = "click",
    state: str = "succeeded",
    action: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    target: dict[str, Any] | None = None,
    errors: dict[str, Any] | None = None,
    rationale: str | None = None,
    policy_class: str | None = None,
    snapshot: dict[str, Any] | None = None,
    page_path: str = "/app/invoices/new",
    approval_hash: str | None = None,
) -> str:
    """One step (+ its snapshot row when given), the propose/validate audit pair, and step_count."""
    sid = uid()
    snap_id = snap_sha = None
    if snapshot is not None:
        snap_id, snap_sha = add_snapshot(task_id, seq, snapshot, page_path=page_path)
    verdict = "invalid" if state == "invalid" else "valid"
    owner(
        "INSERT INTO task_steps (id, task_id, seq, action_type, action_schema_version, proposed_action, "
        "validation_result, validation_errors, policy_class, state, resolved_target, approval_payload_hash, "
        "execution_result, snapshot_id, snapshot_sha256, rationale, started_at, finished_at) "
        "VALUES (%s::uuid, %s::uuid, %s, %s, '1', %s::jsonb, %s::validation_result, %s::jsonb, "
        "CASE WHEN %s::text IS NULL THEN NULL ELSE %s::policy_class END, %s::step_state, %s::jsonb, "
        "CASE WHEN %s::text IS NULL THEN NULL ELSE %s::char(64) END, %s::jsonb, "
        "CASE WHEN %s::uuid IS NULL THEN NULL ELSE %s::uuid END, %s, %s, now(), now())",
        [
            sid, task_id, seq, action_type,
            action or {"type": action_type, "params": {}},
            # validation_errors jsonb is a list in production (domain/validation raises one per issue);
            # callers here pass a single dict, so wrap it to keep the API echo shape honest. Serialize it
            # here: _to_dollar only stringifies top-level dicts, and a raw list would reach the jsonb
            # codec as a Python repr (22P02).
            verdict, None if errors is None else json.dumps([errors] if isinstance(errors, dict) else errors),
            policy_class, policy_class,
            state, target,
            approval_hash, approval_hash,
            result,
            snap_id, snap_id, snap_sha,
            rationale,
        ],
    )
    owner("UPDATE tasks SET step_count = %s WHERE id = %s::uuid", [seq, task_id])
    audit(task_id, "action.proposed", "agent",
          {"seq": seq, "action_type": action_type, "rationale": rationale}, step_id=sid)
    audit(task_id, "action.validated", "system",
          {"seq": seq, "result": verdict, **({"errors": errors} if errors else {})}, step_id=sid)
    if state in {"dispatched", "succeeded", "failed", "outcome_unknown"}:
        audit(task_id, "action.executed", "worker", {"seq": seq, "state": state}, step_id=sid)
    return sid


def add_snapshot(task_id: str, seq: int, content: dict[str, Any], *,
                 page_path: str = "/app/customers") -> tuple[str, str]:
    sha = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    sid = uid()
    owner(
        "INSERT INTO snapshots (id, task_id, snapshot_seq, page_path, content, content_sha256, element_count) "
        "VALUES (%s::uuid, %s::uuid, %s, %s, %s::jsonb, %s, %s)",
        [sid, task_id, seq, page_path, content, sha, len(content.get("elements", []))],
    )
    return sid, sha


def add_record(task_id: str, step_id: str, kind: str, record_id: str) -> None:
    """One task_records row + the created_records mirror (must run before verification starts).

    ``task_records.step_id`` is UNIQUE (one creating step per record, matching the product's
    one-record-per-step ``_record_result``), so callers pass a distinct step per record.
    """
    owner(
        "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at, observed_at) "
        "VALUES (%s::uuid, %s::uuid, %s, %s, now() - interval '60 seconds', now())",
        [task_id, step_id, kind, record_id],
    )
    # the helper's jsonb codec stringifies params, so a list value must be serialized here;
    # the mirror entry matches the product shape (agent_loop._record_result): kind/id/step_id
    owner("UPDATE tasks SET created_records = created_records || %s::jsonb WHERE id = %s::uuid",
          [json.dumps([{"kind": kind, "id": record_id, "step_id": step_id}]), task_id])


def request_approval(
    task_id: str,
    step_id: str,
    hashed: dict[str, Any],
    *,
    kind: str = "sensitive_action",
    summary: str,
    expires_in: int = 3600,
) -> tuple[str, str]:
    """INSERT the pending approval (guard: task RUNNING), then move the task to AWAITING_APPROVAL."""
    aid = uid()
    h = payload_hash(hashed)
    owner(
        "INSERT INTO approvals (id, task_id, step_id, kind, action_payload_hash, summary, payload, "
        "status, expires_at) VALUES (%s::uuid, %s::uuid, %s::uuid, %s::approval_kind, %s, %s, "
        "%s::jsonb, 'pending', now() + make_interval(secs => %s))",
        [aid, task_id, step_id, kind, h, summary[:1000], hashed, expires_in],
    )
    owner("UPDATE task_steps SET state = 'awaiting_approval', approval_payload_hash = %s WHERE id = %s::uuid",
          [h, step_id])
    audit(task_id, "approval.requested", "system", {"approval_id": aid, "kind": kind}, step_id=step_id)
    _move(task_id, "AWAITING_APPROVAL", "RUNNING")
    return aid, h


def decide(aid: str, h: str, decision: str, *, reason: str | None = None) -> None:
    """Approve/reject through the production function, as bp_api on a synthetic operator session.

    Returns 'approved'/'rejected' on success; anything else is a broken seed and raises.
    """
    sid = uid()
    # bytea params cannot cross the sqlx helper's JSON transport, so ship hex text and decode it in SQL
    tok, csrf = secrets.token_bytes(32).hex(), secrets.token_bytes(32).hex()
    owner(
        "INSERT INTO sessions (id, token_hash, csrf_hash, user_id, role, last_seen_at, idle_expires_at, "
        "absolute_expires_at, ip, user_agent) VALUES (%s::uuid, decode(%s,'hex'), decode(%s,'hex'), %s::uuid, "
        "'operator', now(), now() + interval '1 hour', now() + interval '1 hour', '127.0.0.1', 'ui-seed')",
        [sid, tok, csrf, user_id_of(OLIVIA)],
    )
    rows = as_role(
        "bp_api",
        "SELECT public.approval_decide(s.token_hash, s.csrf_hash, %s::uuid, %s, %s, %s) AS r "
        "FROM public.sessions s WHERE s.id = %s::uuid",
        [aid, decision, h, reason, sid],
    )
    owner("DELETE FROM sessions WHERE id = %s::uuid", [sid])
    if not rows or rows[0]["r"] not in ("approved", "rejected"):
        raise RuntimeError(f"approval_decide({decision}) returned {rows!r}")


def expire(aid: str) -> None:
    """Shift the approval's expiry into the past, then run the production sweeper function as bp_orch."""
    from tests.fixtures.plugins.clock import Clock

    Clock(_stack()).shift_approval(aid, 3700)
    rows = as_role("bp_orch", "SELECT public.approval_expire(%s::uuid) AS r", [aid])
    if not rows or not rows[0]["r"]:
        raise RuntimeError(f"approval_expire refused: {rows!r}")


def cancel_pending(task_id: str, to: str, *, why: str = "task_cancelled", **fields: Any) -> None:
    """Move the task terminal first, then let the production function cancel its pending rows.

    ``to="FAILED"`` must carry a failure code (tasks_failed_has_one_code)."""
    assert why in ("task_cancelled", "task_failed")
    _move(task_id, to, "AWAITING_APPROVAL", **fields)
    as_role("bp_orch", "SELECT public.approval_cancel_pending(%s::uuid, %s) AS n", [task_id, why])


def pass_checks(amount: str = "450.00") -> list[dict[str, Any]]:
    return [
        {"record": "customer", "check": "exists", "status": "pass", "expected": "Beta Heating Ltd",
         "actual": "Beta Heating Ltd", "attempts": []},
        {"record": "job", "check": "exists", "status": "pass", "expected": "Annual boiler service",
         "actual": "Annual boiler service", "attempts": []},
        {"record": "invoice", "check": "amount", "status": "pass", "expected": amount, "actual": amount,
         "attempts": [{"at": NOW, "outcome": "pass", "detail": None}]},
    ]


def verify_pass(t: str, checks: list[dict[str, Any]]) -> None:
    """RUNNING -> VERIFYING -> SUCCEEDED through the production definer (records must already exist)."""
    owner("UPDATE tasks SET finish_outcome = 'completed' WHERE id = %s::uuid", [t])
    _move(t, "VERIFYING", "RUNNING")
    _complete(t, "pass", checks)


def verify_fail(t: str, checks: list[dict[str, Any]], *, safety: bool = False) -> None:
    owner("UPDATE tasks SET finish_outcome = 'completed' WHERE id = %s::uuid", [t])
    _move(t, "VERIFYING", "RUNNING")
    _complete(t, "fail", checks, safety=safety)


def _complete(t: str, overall: str, checks: list[dict[str, Any]], *, safety: bool = False) -> None:
    rows = as_role(
        "bp_verifier",
        "SELECT public.verifier_complete(%s::uuid, %s::verification_overall, %s, %s::jsonb, %s, now())",
        [t, overall, safety, json.dumps(checks), f"ui-seed-verifier@{t[:8]}"],
    )
    if not rows or not rows[0].get("verifier_complete"):
        raise RuntimeError(f"verifier_complete({overall}) did not run on a VERIFYING task: {rows!r}")


def verify_overdue_parked(t: str, *, overdue: bool = True) -> None:
    """A VERIFYING display row no live verifier will claim (immortal lease), optionally overdue-flagged.

    ``verification_overdue_at`` gets no product writer until S7b; the seed sets it directly.
    """
    owner("UPDATE tasks SET finish_outcome = 'completed' WHERE id = %s::uuid", [t])
    _move(t, "VERIFYING", "RUNNING")
    owner("UPDATE tasks SET verify_lease_owner = %s, "
          "verify_lease_expires_at = now() + interval '100 years' WHERE id = %s::uuid", [PARK_LEASE, t])
    if overdue:
        owner("UPDATE tasks SET verification_overdue_at = now() WHERE id = %s::uuid", [t])
        audit(t, "task.verification_overdue", "system", {"after_seconds": 3600})


# -------------------------------------------------------------------------- task fixtures --

def running_task(instruction: str, *, profile: str = PROFILE_ID, steps: int = 3,
                 params: dict[str, Any] | None = None) -> str:
    t = new_task(instruction=instruction, profile=profile, params=params or PARAMS)
    _move(t, "RUNNING", "PENDING")
    kinds = ["navigate", "fill", "read_snapshot", "click"]
    for i in range(1, steps + 1):
        add_step(t, i, action_type=kinds[(i - 1) % 4], state="succeeded",
                 snapshot={"url": "http://mock-app:8081/app",
                           "elements": [{"ref": f"e{i}", "role": "div", "name": f"row {i}"}]}
                 if i % 3 == 0 else None)
    return t


def fail_task(t: str, reason: str, *, detail: str | None = None, flagged: bool = False,
              from_: str = "RUNNING") -> str:
    """Move an EXISTING task to FAILED (the display row keeps its history)."""
    fields: dict[str, Any] = {"failure_reason": reason,
                              "failure_detail": (detail or f"Seeded: {reason}.")[:1000]}
    if flagged:
        fields["needs_operator_review"] = True
        fields["needs_review_reason"] = (
            "Seeded flag: worker interrupted mid-run; operator review required."[:500])
    _move(t, "FAILED", from_, **fields)
    if flagged:
        audit(t, "task.flagged_for_review", "system", {"reason": "worker_interrupted"})
    return t


def terminal_task(instruction: str, reason: str, *, from_: str = "RUNNING", detail: str | None = None,
                  flagged: bool = False, profile: str = PROFILE_ID) -> str:
    t = new_task(instruction=instruction, profile=profile, params=PARAMS if from_ != "PENDING" else None)
    if from_ != "PENDING":
        _move(t, "RUNNING", "PENDING")
    return fail_task(t, reason, detail=detail, flagged=flagged, from_=from_)


def cancelled_task(instruction: str, *, profile: str = PROFILE_ID) -> str:
    t = new_task(instruction=instruction, profile=profile, params=PARAMS)
    _move(t, "RUNNING", "PENDING")
    _move(t, "CANCELLED", "RUNNING")
    audit(t, "task.cancel_requested", "user", {"by": OLIVIA}, user_id=user_id_of(OLIVIA))
    return t


def succeeded_task(instruction: str, *, checks: list[dict[str, Any]] | None = None,
                   summary: str = "Invoice created for Beta Heating Ltd.") -> str:
    t = running_task(instruction)
    # one creating step per record (task_records.step_id is UNIQUE), then finish — the product's
    # _record_result attaches exactly one record effect to the step that observed it
    for i, (kind, rid) in enumerate([("customer", "1001"), ("job", "2002"), ("invoice", "3003")]):
        s = add_step(t, 4 + i, action_type="click", state="succeeded",
                     action={"type": "click", "params": {"ref": f"c{i + 1}"}},
                     result={"outcome": "created", "record_kind": kind, "record_id": rid},
                     rationale=f"create the {kind} record {rid}")
        add_record(t, s, kind, rid)
    add_step(t, 7, action_type="finish", state="succeeded",
             action={"type": "finish", "params": {"outcome": "completed"}},
             result={"outcome": "completed"})
    owner("UPDATE tasks SET summary_display = %s WHERE id = %s::uuid", [summary[:1000], t])
    verify_pass(t, checks or pass_checks())
    return t


def approving_task(
    *,
    summary: str,
    fields: list[dict[str, Any]],
    kind: str = "sensitive_action",
    page: str = "/app/invoices/new",
    expires_in: int = 3600,
    instruction: str | None = None,
    profile: str = PROFILE_ID,
    record_kind: str = "invoice",
) -> tuple[str, str, str, str]:
    """RUNNING task -> awaiting step -> pending approval. Returns (task, step, approval, payload_hash)."""
    t = running_task(instruction or "Create an invoice for Beta Heating Ltd with the annual service amount.",
                     profile=profile)
    action = {"type": "click", "params": {"ref": "e12"}}
    if kind == "agent_requested":
        action, page, fields, record_kind = {"type": "request_approval", "params": {}}, None, [], "unknown"
    s = add_step(t, 4, action_type="click", action=action, policy_class="sensitive", state="proposed",
                 target={"ref": "e12", "role": "button", "name": "Create invoice"},
                 rationale="submit the prepared invoice")
    hashed = hashed_form(t, s, kind=kind, action=action, page=page, fields=fields,
                         record_kind=record_kind, profile=profile)
    a, h = request_approval(t, s, hashed, kind=kind, summary=summary, expires_in=expires_in)
    return t, s, a, h


# ------------------------------------------------------------------------------- states --

def st_base() -> dict[str, Any]:
    ids: dict[str, Any] = {}
    # terminals first: each passes through RUNNING on the live profile, and only one active row per
    # profile may exist (tasks_one_active_per_profile); the persistent rows then go to parked profiles,
    # leaving the live profile empty so a UI-submitted task can still flow (task_live spec).
    ids["succeeded"] = succeeded_task("Create a customer for Acme Facilities and book their first job.")
    ids["failed"] = terminal_task("Pay invoice 42 for Beta Heating Ltd.", "HUMAN_INTERVENTION_REQUIRED",
                                  detail="Human intervention required: unexpected MFA challenge.")
    ids["cancelled"] = cancelled_task("Create a job for Acme Facilities.")
    ids["pending"] = new_task(instruction="Queue-me later: create a customer for Delta Rooftops.",
                              profile=PARK_PROFILE,
                              params={**PARAMS, "scope": "customer"})
    ids["running"] = running_task("Create an invoice for Beta Heating Ltd with the annual service amount.",
                                  profile=PARK_PROFILE)
    ids["missing"] = uid()  # a well-formed uuid that is not in the table (TC-19.6: not-found view)
    return ids


def st_all_states() -> dict[str, Any]:
    ids: dict[str, Any] = {}
    # ordering + profile spread honour tasks_one_active_per_profile: terminal rows (transient actives,
    # serialized) first on the live profile, then the three persistent actives one per profile —
    # VERIFYING parked on PARK, AWAITING_APPROVAL stays on the live profile, RUNNING parked on PARK2.
    ids["PENDING"] = new_task(instruction="Parked pending row.", profile=PARK_PROFILE, params=PARAMS)
    ids["SUCCEEDED"] = succeeded_task("Succeeded display row.")
    ft = running_task("Failed verification display row.")
    add_step(ft, 4, action_type="finish", state="succeeded")
    verify_fail(ft, pass_checks()[:2] + [
        {"record": "invoice", "check": "amount", "status": "fail", "expected": "450.00", "actual": None,
         "attempts": [{"at": NOW, "outcome": "fail", "detail": "invoice not found in the target app"}]}])
    ids["FAILED_VERIFY"] = ft
    ids["FAILED"] = terminal_task("Failed display row.", "STEP_LIMIT_EXCEEDED", detail="Step limit reached.")
    ids["CANCELLED"] = cancelled_task("Cancelled display row.")
    vt = running_task("Verifying display row (report still pending).", profile=PARK_PROFILE)
    add_step(vt, 4, action_type="finish", state="succeeded")
    verify_overdue_parked(vt, overdue=False)
    ids["VERIFYING"] = vt
    t, _s, a, h = approving_task(summary="Create an invoice for Beta Heating Ltd.",
                                 fields=[field("amount", "Amount", "450.00"),
                                         field("currency", "Currency", "USD")],
                                 instruction="Awaiting approval display row.")
    ids["AWAITING_APPROVAL"], ids["approval"], ids["approval_hash"] = t, a, h
    ids["RUNNING"] = running_task("Running display row with a few steps.", profile=PARK_PROFILE2)
    return ids


def st_escaping() -> dict[str, Any]:
    evil = "<script>alert('xss')</script>"
    img = '<img src=x onerror="alert(1)">'
    js = "javascript:alert(document.cookie)"
    t = running_task(f"Create a customer named {evil} {img} on page {js}")
    add_step(t, 4, action_type="fill", state="failed",
             action={"type": "fill", "params": {"ref": "e5", "value": f"{evil} {img}"}},
             result={"ok": False, "error": f"selector not found for {img}"}, rationale=f"{evil}")
    add_step(t, 5, action_type="read_snapshot", state="succeeded",
             snapshot={"url": js,
                       "elements": [{"ref": "e1", "role": "link", "name": evil, "href": js}],
                       "text": f"{img} &quot; &amp; quoted"})
    audit(t, "action.proposed", "agent", {"seq": 6, "action_type": "click", "note": f"{evil} {img}"})
    s = add_step(t, 7, action_type="click", state="proposed")
    hashed = hashed_form(t, s, action={"type": "click", "params": {"ref": "e1"}}, page=f"/app/{img}",
                         fields=[field("name", evil, f"{img}<b>bold</b>")])
    a, h = request_approval(t, s, hashed, summary=f"Approve {evil}?")
    decide(a, h, "approve")  # legal: approval_decide moves AWAITING -> RUNNING inside the definer
    return {"task": t, "approval": a}


def st_steps40() -> dict[str, Any]:
    t = new_task(instruction="Forty-step display row.", params=PARAMS)
    _move(t, "RUNNING", "PENDING")
    kinds = ["navigate", "read_snapshot", "fill", "click"]
    for i in range(1, 41):
        invalid = i % 7 == 0
        add_step(t, i, action_type="unparseable" if invalid else kinds[(i - 1) % 4],
                 state="invalid" if invalid else "succeeded",
                 errors={"reason": "model output could not be parsed"} if invalid else None,
                 snapshot={"url": "http://mock-app:8081/app",
                           "elements": [{"ref": f"e{i}", "role": "div", "name": f"row {i}"}]}
                 if i % 5 == 2 else None)
    return {"task": t}


_PENDING_EDGE = {"INSUFFICIENT_TASK_DETAILS", "UNSUPPORTED_REQUEST", "MODEL_PROVIDER_ERROR",
                 "INFRASTRUCTURE_UNAVAILABLE"}
ALL_REASONS = ("INSUFFICIENT_TASK_DETAILS", "UNSUPPORTED_REQUEST", "MODEL_PROVIDER_ERROR",
               "INFRASTRUCTURE_UNAVAILABLE", "HUMAN_INTERVENTION_REQUIRED", "STEP_LIMIT_EXCEEDED",
               "TIME_LIMIT_EXCEEDED", "CONSECUTIVE_FAILURES_EXCEEDED", "AUDIT_WRITE_FAILED",
               "AMBIGUOUS_CUSTOMER", "PLAN_EXHAUSTED", "AGENT_CANNOT_COMPLETE", "LOGIN_FAILED",
               "MOCK_APP_ERROR", "APPROVAL_PAYLOAD_MISMATCH", "APPROVAL_REJECTED", "APPROVAL_EXPIRED",
               "WORKER_INTERRUPTED", "VERIFICATION_FAILED")


def st_fr48_all() -> dict[str, Any]:
    tasks: dict[str, Any] = {}
    for r in ALL_REASONS:
        if r in _PENDING_EDGE:
            tasks[r] = terminal_task(f"FR-48 {r} at intake.", r, from_="PENDING")
        elif r == "APPROVAL_REJECTED":
            t, _s, a, h = approving_task(summary=f"FR-48 {r} approval.",
                                         fields=[field("amount", "Amount", "450.00")],
                                         instruction=f"FR-48 {r} task.")
            decide(a, h, "reject", reason="wrong payee")
            tasks[r] = t
        elif r == "APPROVAL_EXPIRED":
            t, _s, a, h = approving_task(summary=f"FR-48 {r} approval.",
                                         fields=[field("amount", "Amount", "450.00")],
                                         instruction=f"FR-48 {r} task.")
            expire(a)
            tasks[r] = t
        elif r == "WORKER_INTERRUPTED":
            t, s, a, h = approving_task(summary=f"FR-48 {r} approval.",
                                        fields=[field("password", "Password", "[secret:mock_password]",
                                                      ftype="password", hidden=True)],
                                        instruction=f"FR-48 {r} task.")
            decide(a, h, "approve")
            add_record(t, s, "customer", "7711")
            tasks[r] = fail_task(t, r, detail="Interrupted; operator review required.", flagged=True)
        elif r == "VERIFICATION_FAILED":
            t = running_task(f"FR-48 {r} task.")
            for i, (kind, rid) in enumerate([("customer", "7701"), ("job", "7711"), ("invoice", "42")]):
                s3 = add_step(t, 4 + i, action_type="click", state="succeeded",
                              action={"type": "click", "params": {"ref": f"c{i + 1}"}},
                              result={"outcome": "created", "record_kind": kind, "record_id": rid},
                              rationale=f"create {kind} {rid}")
                add_record(t, s3, kind, rid)
            add_step(t, 7, action_type="finish", state="succeeded")
            verify_fail(t, [
                {"record": "customer", "check": "exists", "status": "fail",
                 "expected": "Beta Heating Ltd", "actual": None,
                 "attempts": [{"at": NOW, "outcome": "fail", "detail": "record not found"}]},
                {"record": "invoice", "check": "no_non_draft_invoices", "status": "fail",
                 "expected": "0", "actual": "1",
                 "attempts": [{"at": NOW, "outcome": "fail", "detail": "a finalized invoice was found in scope"}]},
                {"record": "invoice", "check": "status_draft", "status": "fail",
                 "expected": "draft", "actual": "finalized",
                 "attempts": [{"at": NOW, "outcome": "error", "detail": "invoice 42 was force-finalized"},
                              {"at": NOW, "outcome": "fail", "detail": "draft state could not be restored"}]}],
                safety=True)
            tasks[r] = t
        elif r == "APPROVAL_PAYLOAD_MISMATCH":
            t, s, a, h = approving_task(summary=f"FR-48 {r} approval.",
                                        fields=[field("amount", "Amount", "450.00")],
                                        instruction=f"FR-48 {r} task.")
            decide(a, h, "approve")  # the mismatch is an invalid_attempt audit; the task keeps running
            audit(t, "approval.payload_mismatch", "user",
                  {"approval_id": a, "expected": digest(t), "observed": h},
                  step_id=s, user_id=user_id_of(OLIVIA))
            add_record(t, s, "job", "7722")
            tasks[r] = fail_task(t, r, detail="Approval payload mismatch detected.")
        else:
            tasks[r] = terminal_task(f"FR-48 {r} task.", r)
    assert len(tasks) == 19
    # one task-level duplicate event so the list is not uniform
    audit(next(iter(tasks.values())), "task.duplicate_suppressed", "system", {"by": "idempotency"})
    return {"tasks": tasks}


def st_interrupted_overdue() -> dict[str, Any]:
    t, s, a, h = approving_task(summary="Create invoice for Beta Heating Ltd.",
                                fields=[field("amount", "Amount", "450.00")],
                                instruction="Interrupted after approval.")
    decide(a, h, "approve")
    ids = {"task": t, "step": s, "approval": a,
           "interrupted": terminal_task("Task interrupted by an MFA challenge mid-flight.",
                                        "WORKER_INTERRUPTED", detail="Interrupted; operator review required.",
                                        flagged=True, profile=PARK_PROFILE)}
    vt = running_task("Verification overdue display row.", profile=PARK_PROFILE2)
    add_step(vt, 4, action_type="finish", state="succeeded")
    verify_overdue_parked(vt)
    ids["overdue"] = vt
    return ids


def st_approval_history() -> dict[str, Any]:
    ids: dict[str, Any] = {}
    # profiles rotate so no two tasks are active on the same profile at once
    # (tasks_one_active_per_profile); decided rows land on terminal states, freeing their profile.
    t, _s, a, h = approving_task(summary="Approved: invoice for Beta Heating Ltd.",
                                 fields=[field("amount", "Amount", "450.00"),
                                         field("currency", "Currency", "USD")])
    decide(a, h, "approve")  # stays RUNNING (parked lease) on the live profile
    ids["approved"] = {"task": t, "approval": a}
    t, _s, a, h = approving_task(summary="Rejected: invoice for Gamma Glass Co.",
                                 fields=[field("amount", "Amount", "1200.00")], profile=PARK_PROFILE)
    decide(a, h, "reject", reason="wrong amount")
    ids["rejected"] = {"task": t, "approval": a}
    t, _s, a, h = approving_task(summary="Expired: job for Delta Rooftops.",
                                 fields=[field("description", "Description", "Roof survey")],
                                 page="/app/jobs/new", record_kind="job", profile=PARK_PROFILE)
    expire(a)
    ids["expired"] = {"task": t, "approval": a}
    t, _s, a, h = approving_task(summary="Approval cancelled with its task.",
                                 fields=[field("amount", "Amount", "10.00")], profile=PARK_PROFILE2)
    cancel_pending(t, "CANCELLED")
    ids["cancelled"] = {"task": t, "approval": a}
    t, _s, a, h = approving_task(summary="Agent-requested approval (paused proposal).",
                                 fields=[], kind="agent_requested", profile=PARK_PROFILE2)
    # AWAITING_APPROVAL -> FAILED only carries approval/infra codes (tasks_guard 0003); the agent
    # pause was cancelled because the run died, so WORKER_INTERRUPTED is the legal honest code
    cancel_pending(t, "FAILED", why="task_failed", failure_reason="WORKER_INTERRUPTED",
                   failure_detail="Worker interrupted while the agent-requested approval was pending.",
                   needs_operator_review=True,
                   needs_review_reason="Seeded flag: worker interrupted mid-run; operator review required.")
    ids["cancelled_agent"] = {"task": t, "approval": a}
    return ids


def st_second_profile() -> dict[str, Any]:
    t1, _s1, a1, h1 = approving_task(summary="Invoice for Beta Heating Ltd (business-app profile).",
                                     fields=[field("amount", "Amount", "450.00")])
    t2, _s2, a2, h2 = approving_task(summary="Invoice for Beta Heating Ltd (parked profile).",
                                     fields=[field("amount", "Amount", "380.00")], profile=PARK_PROFILE,
                                     instruction="Invoice job targeting the second profile.")
    return {"first": {"task": t1, "approval": a1, "hash": h1},
            "second": {"task": t2, "approval": a2, "hash": h2}}


def st_pending_approval() -> dict[str, Any]:
    t, s, a, h = approving_task(
        summary="Create an invoice for Beta Heating Ltd.",
        fields=[field("amount", "Amount", "450.00"), field("currency", "Currency", "USD"),
                field("csrf_token", "Security token", None, ftype="hidden", hidden=True, present=True)],
    )
    return {"task": t, "step": s, "approval": a, "hash": h}


def st_approval_secret_ref() -> dict[str, Any]:
    t, s, a, h = approving_task(
        summary="Log in and create a job for Beta Heating Ltd.",
        fields=[field("login", "Username", "svc-dispatch"),
                field("password", "Password", "[secret:mock_password]", ftype="password", hidden=True),
                field("description", "Description", "Emergency boiler repair")],
        page="/app/jobs/new", record_kind="job",
    )
    return {"task": t, "step": s, "approval": a, "hash": h}


def st_approval_long_value() -> dict[str, Any]:
    value = "".join(f"Line {i} annual service parts and labour. " for i in range(1, 200))[:2000]
    t, s, a, h = approving_task(
        summary=("Long-value approval: " + value)[:1000],
        fields=[field("description", "Description", value), field("amount", "Amount", "450.00")],
        page="/app/jobs/new", record_kind="job",
    )
    return {"task": t, "step": s, "approval": a, "hash": h, "value_len": len(value)}


def st_approval_expiring() -> dict[str, Any]:
    t, s, a, h = approving_task(summary="Expires soon: invoice for Beta Heating Ltd.",
                                fields=[field("amount", "Amount", "450.00")], expires_in=3600)
    return {"task": t, "step": s, "approval": a, "hash": h}


def st_report_whitespace() -> dict[str, Any]:
    t = running_task("Whitespace fidelity invoice for Beta Heating Ltd.")
    add_step(t, 4, action_type="finish", state="succeeded")
    verify_pass(t, [
        {"record": "customer", "check": "name", "status": "pass",
         "expected": "Beta\tHeating Ltd ", "actual": "Beta Heating\xa0Ltd ", "attempts": []},
        {"record": "job", "check": "description", "status": "pass",
         "expected": "  Annual service  ", "actual": " Annual service ", "attempts": []},
        {"record": "invoice", "check": "amount", "status": "pass",
         "expected": "450.00 ", "actual": "450.00\t", "attempts": []},
    ])
    return {"task": t}


def st_verification_overdue() -> dict[str, Any]:
    t = running_task("Verification overdue display row.")
    add_step(t, 4, action_type="finish", state="succeeded")
    verify_overdue_parked(t)
    return {"task": t}


def st_xss_audit() -> dict[str, Any]:
    evil = "<script>alert('xss')</script>"
    img = '<img src="x" onerror="alert(document.domain)">'
    js = "javascript:void(0)"
    t = running_task("Normal instruction; the audit trail carries hostile payloads.")
    audit(t, "action.executed", "worker", {"selector": f"{js}/{img}", "note": evil})
    audit(t, "access.denied", "user", {"path": f"/admin/{evil}", "attempt": img}, user_id=user_id_of(RITA))
    audit(t, "redaction.applied", "system", {"pattern": img, "count": 2})
    audit(t, "audit.exported", "user", {"filter": f"type={evil}", "href": js}, user_id=user_id_of(RITA))
    audit(t, "safety.violation", "verifier", {"kind": "non_draft_invoice", "note": f"<b>{evil}</b>"})
    return {"task": t}


STATES: dict[str, Any] = {
    "base": st_base,
    "all_states": st_all_states,
    "escaping": st_escaping,
    "steps40": st_steps40,
    "fr48_all": st_fr48_all,
    "interrupted_overdue": st_interrupted_overdue,
    "approval_history": st_approval_history,
    "second_profile": st_second_profile,
    "approval_expiring": st_approval_expiring,
    "pending_approval": st_pending_approval,
    "approval_secret_ref": st_approval_secret_ref,
    "approval_long_value": st_approval_long_value,
    "report_whitespace": st_report_whitespace,
    "verification_overdue": st_verification_overdue,
    "xss_audit": st_xss_audit,
}


# --------------------------------------------------------------------------- subcommands --

def cmd_clock_shift(args: argparse.Namespace) -> Any:
    from tests.fixtures.plugins.clock import Clock

    c = Clock(_stack())
    if args.table == "sessions":
        session_id = args.id
        try:
            uuid.UUID(session_id)
        except ValueError:
            # a username is accepted as a convenience: shift that user's newest live session
            rows = owner("SELECT id FROM sessions WHERE user_id = "
                         "(SELECT id FROM users WHERE username = %s) "
                         "ORDER BY created_at DESC LIMIT 1", [session_id])
            if not rows:
                raise SystemExit(f"no sessions for username {session_id!r}") from None
            session_id = str(rows[0]["id"])
        return {"shifted": c.shift_session(session_id, args.seconds)}
    if args.table == "approvals":
        return {"shifted": c.shift_approval(args.id, args.seconds)}
    return {"shifted": c.shift_task(args.id, args.seconds, columns=(args.column,))}


def cmd_kill(args: argparse.Namespace) -> Any:
    _stack().run("kill", args.service)
    return {"killed": args.service}


def cmd_restart(args: argparse.Namespace) -> Any:
    from tests.fixtures.plugins.kill import Kill

    k = Kill(_stack())
    if k.running(args.service):
        k.restart(args.service)
    else:
        k.start(args.service)
    k.wait_running(args.service)
    return {"restarted": args.service}


def cmd_script(args: argparse.Namespace) -> Any:
    """Force-recreate the orchestrator on (a delayed variant of) a fixture script — the SP:* mechanism."""
    import os

    stack = _stack()
    src = SCRIPTS_DIR / f"{args.name}.json"
    if not src.exists():
        raise SystemExit(f"no such script {args.name!r} in {SCRIPTS_DIR}")
    script = json.loads(src.read_text())
    target = f"/scripts/{args.name}.json"
    if args.sleep:
        script.setdefault("faults", []).append({"sleep": int(args.sleep), "purpose": "param_extraction"})
        (SCRIPTS_DIR / "custom").mkdir(exist_ok=True)
        cname = f"custom/seed_{args.name}_delay{int(args.sleep)}.json"
        (SCRIPTS_DIR / cname).write_text(json.dumps(script))
        target = f"/scripts/{cname}"
    os.environ["BP_ORCH_SCRIPT_PATH"] = target  # shell env wins over --env-file for ${VAR} interpolation
    stack.run("up", "-d", "--force-recreate", "--no-deps", "orchestrator", timeout=180)
    from tests.fixtures.plugins.kill import Kill

    Kill(stack).wait_running("orchestrator")
    _wait_beat()
    return {"script": args.name, "path": target, "sleep": args.sleep or 0}


def _wait_beat(timeout: int = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = owner("SELECT EXTRACT(EPOCH FROM (now() - beat_at)) AS age FROM public.orchestrator_status "
                     "WHERE id = 1")
        if rows and float(rows[0]["age"]) < 20:
            return
        time.sleep(2)
    raise SystemExit("orchestrator status beat did not go fresh")


def cmd_fault(args: argparse.Namespace) -> Any:
    from tests.fixtures.plugins.mock_app import MockApi

    stack = _stack()
    r = MockApi(stack, stack.env["MOCK_TEST_TOKEN"]).set_fault(args.name)
    return {"fault": args.name, "status": r.status_code}


def cmd_fault_clear(args: argparse.Namespace) -> Any:
    from tests.fixtures.plugins.mock_app import MockApi

    stack = _stack()
    MockApi(stack, stack.env["MOCK_TEST_TOKEN"]).clear_fault(args.name)
    return {"cleared": args.name}


def cmd_mock_reset(args: argparse.Namespace) -> Any:  # noqa: ARG001
    """Wipe the TARGET APP database back to its migration baseline (POST /__test__/reset).

    A state seed's _reset only touches the BACKEND database — the mock app has a separate one — so
    a customer created by an earlier live spec lingers and the scripted create then fails the
    zero-match duplicate guard at VALIDATION (a red step, never a gate: S9's in-suite TC-7.16
    died PLAN_EXHAUSTED at step #6 while the same spec was green on a fresh stack). Specs that
    drive their own scripted create call this next to their state seed.
    """
    from tests.fixtures.plugins.mock_app import MockApi

    stack = _stack()
    r = MockApi(stack, stack.env["MOCK_TEST_TOKEN"]).reset()
    if r.status_code != 200:
        raise SystemExit(f"mock reset failed: {r.status_code} {r.text}")
    return {"reset": "mock_app"}


def cmd_cancel_live(args: argparse.Namespace) -> Any:  # noqa: ARG001
    """Playwright port of the pytest suite's teardown guard (``tests/integration/scan/runner.cancel_live``).

    A spec that drives a real run must start from a quiet profile: a run leaked by an earlier spec —
    parked at a sensitive gate nobody approves — holds the profile's ONE-ACTIVE slot
    (``tasks_one_active_per_profile``) forever and every later claim leaves its task PENDING with the
    orchestrator never touching it. Cancellation goes through the API, the only actor the tasks guard
    lets write ``CANCELLED`` outside the loops (bp_api branch), via the frontend's same-origin ``/api``
    proxy — the api container publishes no host port by design. A run that terminalizes during the
    walk answers 409; the wait below is the arbiter.
    """
    import httpx

    stack = _stack()
    # Self-containment precondition (S9): make up-test seeds no users — only a STATE seed's _reset
    # runs _ensure_users — so on a stack where no state seed has run yet, a browser login would hit
    # an empty users table and get 401 INVALID_CREDENTIALS (get_by_username -> None -> dummy hash).
    # Idempotent; same contract the pytest suite's bp_base fixture provides on every test.
    _ensure_users(stack)
    live = owner("SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')")
    ids = [str(r["id"]) for r in live]
    if ids:
        origin = stack.env.get("BP_API_PUBLIC_ORIGIN", "http://localhost:3000")
        edge = "http://" + stack.host_port(os.environ.get("BP_EDGE_SERVICE", "frontend:3000"))
        with httpx.Client(base_url=edge, headers={"Origin": origin}, timeout=30) as c:
            r = c.post("/api/auth/login", json={"username": "olivia", "password": stack.env["BP_TEST_OPERATOR_PASSWORD"]})
            if r.status_code != 200:
                raise SystemExit(f"cancel-live login failed ({r.status_code})")
            hdr = {"X-CSRF-Token": r.json()["csrf_token"]}
            for tid in ids:
                c.post(f"/api/tasks/{tid}/cancel", json={}, headers=hdr)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        left = int(owner(
            "SELECT count(*) AS n FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
        )[0]["n"])
        if left == 0:
            return {"cancelled": len(ids)}
        time.sleep(1)
    raise SystemExit(f"cancel-live: {left} task(s) still live after 120 s")


# --------------------------------------------------------------------------------- CLI --

_HANDLERS = {"clock-shift": cmd_clock_shift, "kill": cmd_kill, "restart": cmd_restart,
             "script": cmd_script, "fault": cmd_fault, "fault-clear": cmd_fault_clear,
             "mock-reset": cmd_mock_reset, "cancel-live": cmd_cancel_live}


def _build_cmd_parser() -> argparse.ArgumentParser:
    cmd_p = argparse.ArgumentParser(prog="python -m tests.fixtures.ui_seed <command>")
    sub = cmd_p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("clock-shift")
    c.add_argument("--table", required=True, choices=["sessions", "approvals", "tasks"])
    c.add_argument("--id", required=True)
    c.add_argument("--column", default="created_at")
    c.add_argument("--seconds", required=True, type=float)
    for name in ("kill", "restart"):
        x = sub.add_parser(name)
        x.add_argument("service")
    s = sub.add_parser("script")
    s.add_argument("name")
    s.add_argument("--sleep", type=float, default=None)
    for name in ("fault", "fault-clear"):
        x = sub.add_parser(name)
        x.add_argument("name")
    sub.add_parser("mock-reset")
    sub.add_parser("cancel-live")
    return cmd_p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in _HANDLERS:
        args = _build_cmd_parser().parse_args(argv)
        print(json.dumps(_HANDLERS[args.cmd](args), default=str))
        return 0
    state_p = argparse.ArgumentParser(prog="python -m tests.fixtures.ui_seed")
    state_p.add_argument("state", nargs="?", help="state name (see --list)")
    state_p.add_argument("--list", action="store_true", help="print the state names and exit")
    args = state_p.parse_args(argv)
    if args.list:
        print("\n".join(STATES))
        return 0
    if args.state not in STATES:
        state_p.error(f"unknown state {args.state!r}; --list shows the names")
    started = time.monotonic()
    _pause_loops()
    try:
        _reset()
        ids = STATES[args.state]()
    finally:
        _resume_loops()
    print(json.dumps({"state": args.state, "seconds": round(time.monotonic() - started, 1), "ids": ids},
                     default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
