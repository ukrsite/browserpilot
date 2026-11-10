# ruff: noqa: E501
"""ST-34: host exposure and topology of the compose stack (QA TC-S.34, plan S9 compose consolidation).

S9 folds ``frontend`` into ``docker-compose.yml`` and removes the nginx ``tracer-edge`` sidecar, so the host-facing
surface becomes exactly two loopback ports: the operator console (``127.0.0.1:${BP_PORT_FRONTEND:-3000}``) and the
mock-app UI (``127.0.0.1:${BP_PORT_MOCK:-8081}``). The api, the database and the worker RPC are reachable from the
host on NO port; the browser reaches the api only through the frontend's same-origin ``/api/*`` rewrite.

Checks:
* STATIC (con): the DEFAULT config (base file only, no test override) publishes exactly ``3000`` and ``8081`` on
  ``127.0.0.1`` and nothing else; no ``redis`` service exists anywhere in the config.
* RUNTIME (sec, stack): ``docker compose port`` is empty for every internal service; frontend and mock-app answer;
  worker and mock containers cannot reach Postgres; the orchestrator has no listener at all; ``CREATE TEMP TABLE``
  is denied to the application roles (re-asserts the S7a hijack matrix at the S.34 point).
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any

import pytest

from tests.fixtures.plugins.base import ROOT, SqlxError, Stack
from tests.fixtures.plugins.net import Net

pytestmark = pytest.mark.sec

_COMPOSE = ROOT / "docker-compose.yml"
_TEST_COMPOSE = ROOT / "docker-compose.test.yml"


def _default_config() -> dict[str, Any]:
    """Render the DEFAULT (base-file-only) config with placeholder values for every required variable."""
    text = _COMPOSE.read_text(encoding="utf-8")
    env = {name: "placeholder" for name in re.findall(r"\$\{([A-Z0-9_]+):\?", text)}
    import os

    proc = subprocess.run(
        ["docker", "compose", "-f", str(_COMPOSE), "config", "--format", "json"],
        capture_output=True, text=True, timeout=120, env={**os.environ, **env}, cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(proc.stdout)


@pytest.mark.con
@pytest.mark.tc("TC-S.34")
def test_default_config_publishes_only_loopback_3000_and_8081() -> None:
    cfg = _default_config()
    published = {
        (svc, str(p["target"]), p.get("published", ""), p.get("host_ip", p.get("hostIP", "")))
        for svc, v in cfg["services"].items()
        for p in v.get("ports", [])
    }
    assert published == {
        ("frontend", "3000", "3000", "127.0.0.1"),
        ("mock-app", "8081", "8081", "127.0.0.1"),
    }, f"unexpected host surface: {sorted(published)}"


@pytest.mark.con
@pytest.mark.tc("TC-S.34")
def test_no_redis_service_anywhere() -> None:
    cfg = _default_config()
    assert not [s for s in cfg["services"] if "redis" in s.lower()]


@pytest.mark.tc("TC-S.34")
def test_internal_services_publish_no_host_ports(stack: Stack, net: Net) -> None:
    """Nothing but frontend and mock-app is reachable from the host (tap/wire-mock are test-only infra)."""
    for svc, port in [("api", "8000"), ("verifier", "8000"), ("postgres", "5432"), ("mock-db", "5432"),
                      ("browser-worker", "9000"), ("mock-verify", "8082"), ("orchestrator", "9090")]:
        proc = stack.run("port", svc, port, check=False)
        out = proc.stdout.strip()
        # "0.0.0.0:0" / "[::]:0" is compose's own spelling for a mapping that resolves to no host port —
        # an unpublished service prints that instead of nothing on a live stack, so only a real port counts.
        published = [line for line in out.splitlines() if line.strip() and not line.strip().endswith(":0")]
        assert not published, f"{svc}:{port} is published on the host: {proc.stdout!r}"
    assert stack.run("port", "frontend", "3000").stdout.strip() != ""
    assert stack.run("port", "mock-app", "8081").stdout.strip() != ""


@pytest.mark.tc("TC-S.34")
def test_worker_and_mock_cannot_reach_the_database(net: Net) -> None:
    assert net.tcp_connect("browser-worker", "postgres", 5432, timeout=2) is False
    assert net.tcp_connect("mock-app", "postgres", 5432, timeout=2) is False


@pytest.mark.tc("TC-S.34")
def test_orchestrator_has_no_listener(net: Net) -> None:
    assert net.listeners("orchestrator") == []


@pytest.mark.tc("TC-S.34")
def test_application_roles_cannot_create_temp_objects(sqlx) -> None:
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        with pytest.raises(SqlxError) as exc:
            sqlx(role)("CREATE TEMP TABLE s9_hijack_probe (id uuid)")
        assert exc.value.sqlstate == "42501", (role, exc.value.sqlstate)


@pytest.mark.tc("TC-S.34")
def test_ui_reaches_the_api_only_through_the_frontend(edge_url: str) -> None:
    import httpx

    # the same-origin rewrite serves the api through the console; there is no direct api port to try.
    # An unauthenticated data route answers through the edge with the api's own 401 — proof both that the
    # proxy path is live and that the session guard sits behind it. (health is root-level /health on the api
    # and is not part of the /api/* rewrite, so it is deliberately not asserted through the edge here.)
    assert httpx.get(edge_url + "/login", timeout=30).status_code == 200
    assert httpx.get(edge_url + "/api/tasks", timeout=30).status_code == 401
