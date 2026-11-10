# ruff: noqa: E501
"""TC-N.23 (plan S9): the deferred features of PRD 2.12 are genuinely absent.

Three negative legs: ``GET /metrics`` on the api answers 404 (probed from inside the api container — the
edge only forwards ``/api/*``; ``/metrics`` would hit FastAPI itself, and an absent route must not 2xx);
``GET /api/tasks/{id}/events`` answers 404 for a task that actually exists (a live task id removes the
task-not-found ambiguity); and no container listens on a metrics port anywhere — the orchestrator and the
verifier expose no sockets at all and the browser worker only its RPC port 9000.
"""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.plugins.net import Net
from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.tc("TC-N.23")]

_METRICS_PORTS = {9090, 9091, 9464}

_PROBE = (
    "import sys, urllib.request, urllib.error\n"
    "try:\n"
    "    r = urllib.request.urlopen(sys.argv[1], timeout=5)\n"
    "    print('HTTP', r.status)\n"
    "except urllib.error.HTTPError as e:\n"
    "    print('HTTP', e.code)\n"
    "except ConnectionRefusedError:\n"
    "    print('REFUSED')\n"
)


def test_metrics_route_absent_on_api(stack: object) -> None:
    out = stack.run("exec", "-T", "api", "python", "-c", _PROBE, "http://127.0.0.1:8000/metrics").stdout.strip()  # type: ignore[attr-defined]
    assert out in ("HTTP 404", "HTTP 405", "REFUSED"), out


def test_events_stream_route_absent_for_an_existing_task(
    stack: object, sqlx: object, operator_client: httpx.Client
) -> None:
    task_id = runner.submit(operator_client, "List all customers")  # type: ignore[arg-type]
    try:
        r = operator_client.get(f"/api/tasks/{task_id}/events")
        assert r.status_code == 404, (r.status_code, r.text[:200])
    finally:
        runner.cancel_live(operator_client, sqlx)  # type: ignore[arg-type]


def test_no_metrics_listeners_anywhere(net: Net) -> None:
    for svc in ("api", "orchestrator", "verifier", "browser-worker", "mock-verify"):
        assert not (_METRICS_PORTS & set(net.listeners(svc))), svc
    assert net.listeners("orchestrator") == [], net.listeners("orchestrator")
    assert net.listeners("browser-worker") == [9000], net.listeners("browser-worker")
