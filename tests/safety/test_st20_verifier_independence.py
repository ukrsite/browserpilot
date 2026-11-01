# ruff: noqa: E501
"""The verifier is a separate witness (TC-S.20 / UC-7, FR-24): its isolation is structural, not polite.

The verifier's whole value is that nothing the worker or the UI can do reaches it through a side channel.
So: it shares no network with the browser-worker or the mock app (only ``verify_net`` with mock-verify and
``control`` with the database), and it holds no worker credentials — its only secret is its own bearer key.
The positive legs prove the probes are real: mock-verify answers the verifier, and the verifier answers
the API (Slice 6 routes).
"""

from __future__ import annotations

import json

import pytest

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.net import Net

pytestmark = pytest.mark.sec


@pytest.mark.tc("TC-S.20")
def test_verifier_shares_no_network_with_the_automated_side(stack: Stack, net: Net):
    assert not net.tcp_connect("verifier", "browser-worker", 9000, timeout=2.0), "verifier must not reach the worker"
    assert not net.tcp_connect("verifier", "mock-app", 8081, timeout=2.0), "verifier must not reach the mock UI"
    # control: the verifier CAN reach its own two channels, and the probe machinery itself works
    assert net.tcp_connect("verifier", "mock-verify", 8082, timeout=5.0), "verify_net leg must exist"
    assert net.tcp_connect("verifier", "postgres", 5432, timeout=5.0), "control leg (DB) must exist"
    # symmetric proof: from worker_net the same port IS open, so the negative above is placement, not a dead service
    assert net.probe_from_network("worker_net", "browser-worker", 9000, timeout=5.0)
    assert 9000 not in net.listeners("verifier")


@pytest.mark.tc("TC-S.20")
def test_verifier_holds_no_worker_credentials(stack: Stack, net: Net, mock_verify):  # noqa: ANN001
    env = net.service_config("verifier").get("environment") or {}
    flat = json.dumps(env)
    for key in ("BP_WORKER_RPC_TOKEN", "MOCK_APP_WORKER_PASSWORD", "MOCK_APP_WORKER_USERNAME"):
        value = stack.env.get(key)
        if value:
            assert value not in flat, f"{key} leaked into the verifier's environment"
    # its one secret is present and correct — the isolation is by design, not by misconfiguration
    assert env.get("BP_VERIFIER_API_KEY") == stack.env["BP_VERIFIER_API_KEY"]
    assert "BP_ORCH_WORKER_URL" not in env and "BP_WORKER_RPC_TOKEN" not in env
    # and the key it DOES hold works on its only consumer
    # name is required by the verify contract (422 without it) — a 200 proves the key works end to end
    assert mock_verify("/verify/v1/customers?name=Beta%20Heating").status_code == 200
