"""TC-S.35: every worker RPC route is behind a constant-time bearer check.

Unit half: an in-process ASGI app (no Playwright needed) shows that every registered ``/v1/``
route answers 401 for no/wrong/wrong-scheme credentials and something-else for the right one.
Integration halves: the same probe against the live uvicorn worker, and proof that the mock
business app's container never receives the worker's token in its environment.
"""

from __future__ import annotations

import inspect
from typing import Any

import httpx
import pytest
from browserpilot.worker import main as worker_main
from browserpilot.worker.main import RPC_ROUTES, create_app
from browserpilot.worker.settings import WorkerSettings
from pydantic import SecretStr

from tests.fixtures.plugins.canaries import load_canaries
from tests.fixtures.plugins.worker_harness import RPC_TOKEN

pytest.importorskip("playwright")

UNIT_TOKEN = "unit-scan-token-0123456789"
BODIES: dict[str, dict[str, Any]] = {
    "POST": {},
    "GET": {},
    "DELETE": {},
}


def _path(path: str) -> str:
    return path.replace("{task_id}", "t-scan")


@pytest.mark.unit
@pytest.mark.tc("TC-S.35")
async def test_st35_worker_rpc_auth() -> None:
    settings = WorkerSettings(rpc_token=SecretStr(UNIT_TOKEN))
    app = create_app(settings, {})
    assert RPC_ROUTES, "route enumeration found no /v1/ endpoints"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://worker") as client:
        for method, path in sorted(set(RPC_ROUTES)):
            target = _path(path)
            r = await client.request(method, target)
            assert r.status_code == 401, (method, target)
            assert r.json()["error"]["code"] == "unauthorized"
            r = await client.request(
                method, target, headers={"Authorization": "Bearer nope-not-the-token"}
            )
            assert r.status_code == 401, (method, target)
            r = await client.request(
                method, target, headers={"Authorization": f"Basic {UNIT_TOKEN}"}
            )
            assert r.status_code == 401, (method, target, "wrong scheme must not pass")
            r = await client.request(
                method, target, headers={"Authorization": f"Bearer {UNIT_TOKEN}"}
            )
            assert r.status_code != 401, (method, target, "valid token was rejected")
        health = await client.get("/healthz")
        assert health.status_code == 200, "/healthz is intentionally public"


@pytest.mark.unit
def test_auth_uses_constant_time_compare() -> None:
    assert "compare_digest" in inspect.getsource(worker_main)


@pytest.mark.int
@pytest.mark.tc("TC-S.35")
def test_live_worker_rejects_unauthenticated(wfx_worker: Any) -> None:
    with httpx.Client(base_url=wfx_worker.base, timeout=10) as client:
        for method, path in sorted(set(RPC_ROUTES)):
            r = client.request(method, _path(path))
            assert r.status_code == 401, (method, path)
            r = client.request(
                method, _path(path), headers={"Authorization": "Bearer wrong-token-000000"}
            )
            assert r.status_code == 401, (method, path)
            r = client.request(
                method, _path(path), headers={"Authorization": f"Bearer {RPC_TOKEN}"}
            )
            assert r.status_code != 401, (method, path)


@pytest.mark.int
@pytest.mark.tc("TC-S.35")
def test_mock_app_container_has_no_worker_token(stack: Any) -> None:
    token_value = {c.name: c.value for c in load_canaries()}["worker_rpc_token"]
    out = stack.run("exec", "-T", "mock-app", "env").stdout
    assert token_value not in out, "the business app must never hold the worker's bearer token"
