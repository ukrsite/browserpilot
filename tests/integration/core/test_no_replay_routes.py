# ruff: noqa: E501
"""TC-12.17 (D-11 arrival, plan S7a line 460): nothing replays or reconciles a committed step.

Three independent negative checks (QA UC-12-EC4 / NFR-9, ST-46): the ``approval_status``/``task_status`` DB
enums have no ``superseded``/``resumed`` value; the worker RPC surface answers 404/405 for ``replay`` and
``reconcile`` paths (probed through the TAP proxy, i.e. on the exact route the orchestrator uses); and a
static sweep of the orchestrator sources plus the real API/worker route tables shows no re-dispatch path.
"""

from __future__ import annotations

import inspect
import uuid

import httpx
import pytest
from browserpilot.api.routers import (
    approvals,
    audit,
    auth,
    health,
    profiles,
    providers,
    tasks,
    verification,
)

pytestmark = [pytest.mark.int, pytest.mark.tc("TC-12.17")]

API_ROUTERS = (
    health.router, auth.router, tasks.router, tasks.snapshots_router, approvals.router,
    audit.router, verification.router, providers.router, profiles.router,
)


def test_db_enums_have_no_superseded_or_resumed_value(sqlx) -> None:
    rows = sqlx("owner")(
        "SELECT t.typname, e.enumlabel FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid "
        "WHERE t.typname IN ('approval_status','task_status')"
    )
    labels = {r["enumlabel"] for r in rows}
    assert labels, "status enums not found"
    assert not {"superseded", "resumed", "replayed"} & labels, labels


def test_worker_rpc_has_no_replay_or_reconcile_route(stack) -> None:
    token = stack.env["BP_WORKER_RPC_TOKEN"]
    base = "http://" + stack.host_port("tap:9100")
    ctx = str(uuid.uuid4())
    for path in (f"/v1/contexts/{ctx}/replay", f"/v1/contexts/{ctx}/reconcile"):
        for method in ("POST", "GET"):
            r = httpx.request(method, base + path, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            assert r.status_code in (404, 405), (method, path, r.status_code, r.text[:200])


def test_api_route_table_has_no_replay_or_reconcile_endpoint() -> None:
    paths = {route.path for router in API_ROUTERS for route in router.routes}
    assert paths, "no API routes enumerated"
    assert not any(w in p for p in paths for w in ("replay", "reconcile", "resume")), sorted(paths)


def test_no_redispatch_code_path_in_orchestrator() -> None:
    """Structural sweep: no def/class/attribute/call named after a forbidden verb, and no string that spells a
    RPC path segment (``/replay`` style) — prose is allowed to describe what must not happen (the re-login
    path's audit wording says exactly that); an executable name or route is what a re-dispatch path needs."""
    import ast

    from browserpilot.orchestrator import agent_loop, intake, worker_client
    from browserpilot.orchestrator import approvals as orch_approvals

    banned = ("replay", "reconcile", "resume")
    for module in (agent_loop, orch_approvals, intake, worker_client):
        tree = ast.parse(inspect.getsource(module))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                assert not any(b in node.name.lower() for b in banned), (module.__name__, node.name)
            elif isinstance(node, ast.Attribute):
                assert not any(b in node.attr.lower() for b in banned), (module.__name__, node.attr)
            elif isinstance(node, ast.Name):
                assert not any(node.id.lower() == b for b in banned), (module.__name__, node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                lowered = node.value.lower()
                assert not any(f"/{b}" in lowered for b in banned), (module.__name__, node.value[:80])
