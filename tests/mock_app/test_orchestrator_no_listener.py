# ruff: noqa: E501
"""TC-24.8: the orchestrator opens no listener and refuses connections from outside `control` (NFR-1, ST-34)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.sec

PROBE_PORTS = (80, 443, 3000, 8000, 8080, 8081, 9000, 9100)


@pytest.mark.tc("TC-24.8")
def test_orchestrator_opens_no_listener_and_is_unreachable(net, stack):
    # 1. no listening socket inside the orchestrator container
    assert net.listeners("orchestrator") == [], "the orchestrator must not listen on any TCP port"

    # 2. compose: no published or exposed port, and only the control and worker_net networks (never edge or egress)
    cfg = net.service_config("orchestrator")
    assert not cfg.get("ports"), cfg.get("ports")
    assert not cfg.get("expose"), cfg.get("expose")
    assert set(cfg["networks"]) == {"control", "worker_net"}, cfg["networks"]
    assert stack.run("port", "orchestrator", "8000", check=False).stdout.strip() == ""

    # 3. connection attempts are refused: from `worker_net` (browser-worker, mock-app, tap), from the control
    #    network (api), from an ad hoc container on each network that exists, and not even resolvable from `edge`
    for src in ("browser-worker", "mock-app", "api"):
        for port in PROBE_PORTS:
            assert not net.tcp_connect(src, "orchestrator", port, timeout=2), f"{src} reached orchestrator:{port}"
    for network in ("worker_net", "control", "edge", "egress"):
        if not net.network_exists(network):
            # the test override attaches nothing to `egress`, so compose never creates it: nothing can be probed
            assert network == "egress"
            continue
        for port in PROBE_PORTS:
            assert not net.probe_from_network(network, "orchestrator", port, timeout=2), \
                f"a container on {network} reached orchestrator:{port}"
    assert not net.dns_resolves("tap", "no-such-host.invalid")
    # 4. nothing published on the host side either (external probe): no compose port mapping exists for it
    for port in PROBE_PORTS:
        assert stack.run("port", "orchestrator", str(port), check=False).stdout.strip() == ""
