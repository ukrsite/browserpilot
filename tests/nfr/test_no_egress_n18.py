# ruff: noqa: E501
"""TC-N.18 (plan S9): the orchestrator has no egress path, and a run with an unreachable provider fails closed.

The test compose override removes the ``egress`` network from the orchestrator (the base file keeps it for the
production provider call). Three legs: the merged service config lists no ``egress`` for the orchestrator; the
container reaches neither a TEST-NET address nor an RFC-2606 ``.invalid`` name; and the failure mode itself —
with the real Anthropic adapter pointed at the wire-mock and the mock refusing service (HTTP 503 on every
call), the task ends FAILED with the provider failure reason and ZERO executed steps.

Deviation note (report): QA names the outcome "model_provider_unavailable"; the closed FR-48 catalogue has no
such code — the provider-failure code is ``MODEL_PROVIDER_ERROR`` (``INFRASTRUCTURE_UNAVAILABLE`` covers queue
infra), asserted here.
"""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.plugins.net import Net
from tests.integration.scan import runner

pytestmark = [pytest.mark.sec, pytest.mark.tc("TC-N.18")]

_EXT_IP = "192.0.2.1"  # RFC 5737 TEST-NET-1
_INSTRUCTION = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"

# every container in the test project (QA: "from every container"); the DNS leg runs where python exists —
# the postgres images only carry busybox (nc), which the TCP leg falls back to
_ALL = ["api", "orchestrator", "verifier", "browser-worker", "mock-app", "mock-verify",
        "postgres", "mock-db", "tap", "wire-mock"]
_PY = [s for s in _ALL if s not in ("postgres", "mock-db")]


def test_orchestrator_config_has_no_egress_network(net: Net) -> None:
    nets = net.service_config("orchestrator").get("networks") or {}
    keys = set(nets) if isinstance(nets, dict) else set(nets)
    assert "egress" not in keys, sorted(keys)


def test_no_container_reaches_the_public_internet(net: Net) -> None:
    for svc in _ALL:
        assert net.tcp_connect(svc, _EXT_IP, 443, timeout=2) is False, f"{svc} reached TEST-NET"
    for svc in _PY:
        assert net.dns_resolves(svc, "api.invalid") is False, f"{svc} resolved an RFC-2606 name"


def test_unreachable_provider_fails_the_task_with_zero_steps(
    stack, sp, sqlx, operator_client: httpx.Client
) -> None:
    sp.wire("anthropic", script="NEW")
    try:
        sp.wire_fault("status", code=503, times=30)
        task_id = runner.submit(operator_client, _INSTRUCTION)
        final = runner.wait_terminal(operator_client, task_id, timeout=120)
    finally:
        sp.wire_fault_clear()
        sp.use("NEW")
    assert final["status"] == "FAILED", final
    assert final["failure_reason"] == "MODEL_PROVIDER_ERROR", final
    steps = sqlx("owner")("SELECT id FROM task_steps WHERE task_id = %s", [task_id])
    assert steps == [], steps
