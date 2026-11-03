# ruff: noqa: E501
"""TC-25.15 + TC-6.19: the least-privilege wiring at both sides of the process boundary.

(a) TC-25.15 -- every BP_* process refuses to boot when its ``BP_<PROCESS>_DATABASE_URL`` names the wrong database
    role. The check runs at the very top of each entry point, before the scheduler loop, the HTTP listener or any
    LISTEN registration, so a misconfigured orchestrator can never claim a task. The refusals are asserted against the
    real module entry points via ``docker compose run`` of the stack's own services. The plan text assigns the
    arrival-time check to S7a "asserting a clean refusal for each" process; the api/verifier self-check code shipped
    in S6 and is regression-guarded here alongside the orchestrator half.

(b) TC-6.19 (privilege half) -- the same separation one layer down, enforced by grants: bp_api may not touch the
    orchestrator-owned lease column nor consume an approval row; bp_orch may not execute ``approval_decide`` (that is
    bp_api's session/CSRF-checked DEFINER path). Positive controls (bp_orch legitimately writes lease columns) prove
    the denials come from grants, not from typos or missing rows.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.fixtures.plugins.base import SqlxError, Stack

pytestmark = [pytest.mark.int]

_ORCH_CMD = "python -m browserpilot.orchestrator.main"
_API_CMD = "uvicorn browserpilot.api.app:create_app --factory --host 0.0.0.0 --port 8000"
_VERIFIER_CMD = "python -m browserpilot.verifier.main"


def _run_with_wrong_role(
    stack: Stack, service: str, prefix: str, impersonated_role: str, pw_key: str, command: str
):
    dsn = f"postgresql://{impersonated_role}:{stack.env[pw_key]}@postgres:5432/browserpilot"
    return stack.run(
        "run", "--rm", "--no-deps", "-T", service, "sh", "-c",
        f"export {prefix}_DATABASE_URL={dsn} && exec {command}",
        check=False, timeout=180,
    )


@pytest.mark.tc("TC-25.15")
def test_role_mismatch_refuses_startup_before_serving(stack: Stack) -> None:
    cases = [
        ("orchestrator", "BP_ORCH", "bp_api", "POSTGRES_BP_API_PASSWORD", _ORCH_CMD, "orchestrator connected as 'bp_api', expected 'bp_orch'"),
        ("api", "BP_API", "bp_orch", "POSTGRES_BP_ORCH_PASSWORD", _API_CMD, "API refuses to start: connected as database role 'bp_orch', expected 'bp_api'"),
        ("verifier", "BP_VERIFIER", "bp_orch", "POSTGRES_BP_ORCH_PASSWORD", _VERIFIER_CMD, "verifier connected as 'bp_orch', expected 'bp_verifier'"),
    ]
    for service, prefix, user, pw_key, command, needle in cases:
        proc = _run_with_wrong_role(stack, service, prefix, user, pw_key, command)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"{service} started despite wrong role:\n{combined[-2000:]}"
        assert needle in combined, f"{service}: refusal text missing:\n{combined[-2000:]}"
        if service == "api":  # the failure is in lifespan startup: the socket must never reach serving state
            assert "Uvicorn running on" not in combined


@pytest.mark.tc("TC-6.19")
def test_cross_role_column_and_function_writes_are_refused(sqlx: Any) -> None:
    ghost = str(uuid.uuid4())
    denials = [
        ("bp_api", "UPDATE tasks SET lease_owner = 'intruder' WHERE id = %s", [ghost]),
        ("bp_api", "UPDATE approvals SET consumed_at = now() WHERE id = %s", [ghost]),
        ("bp_orch", "SELECT public.approval_decide('\\x'::bytea, '\\x'::bytea, %s::uuid, 'approve', %s::char(64))",
         [ghost, "a" * 64]),
    ]
    for role, sql, params in denials:
        with pytest.raises(SqlxError) as exc:
            sqlx(role)(sql, params)
        assert exc.value.sqlstate == "42501", f"{role}: {sql} -> {exc.value}"
    # positive control: the lease write is exactly what bp_orch is entitled to do
    sqlx("bp_orch")("UPDATE tasks SET lease_owner = 'probe' WHERE id = %s", [ghost])
