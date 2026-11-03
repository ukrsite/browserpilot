# ruff: noqa: E501
"""Self-tests of the NET and compose-prod-like fixtures (no `tc` tag)."""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.int


def test_net_tcp_probe_reports_open_and_blocked_paths(net):
    # open: api and mock-db peers on shared networks
    assert net.tcp_connect("api", "postgres", 5432) is True
    assert net.tcp_connect("mock-app", "mock-db", 5432) is True
    assert net.tcp_connect("orchestrator", "browser-worker", 9000) is True
    # blocked: networks that do not meet, and a port nobody listens on
    assert net.tcp_connect("browser-worker", "postgres", 5432, timeout=2) is False
    assert net.tcp_connect("api", "mock-db", 5432, timeout=2) is False
    assert net.tcp_connect("api", "postgres", 5999, timeout=2) is False
    # name resolution follows the same network boundaries
    assert net.dns_resolves("api", "postgres") is True
    assert net.dns_resolves("api", "mock-db") is False


def test_net_listener_probe_from_a_chosen_network_and_listing(net):
    assert 8081 in net.listeners("mock-app")
    assert 9000 in net.listeners("browser-worker")
    assert net.listeners("orchestrator") == []
    assert net.network_exists("worker_net") and net.network_exists("edge")
    assert net.probe_from_network("worker_net", "mock-app", 8081) is True
    assert net.probe_from_network("edge", "api", 8000) is True
    # S7a (TC-24.3, NFR-15) moved mock-app off `edge` onto a dedicated publish network so the api's zone stays
    # blind to it; the old positive probe is now the blindness invariant: edge must NOT reach mock-app.
    assert net.probe_from_network("edge", "mock-app", 8081, timeout=2) is False
    assert net.probe_from_network("edge", "browser-worker", 9000, timeout=2) is False
    assert net.probe_from_network("worker_net", "postgres", 5432, timeout=2) is False
    with pytest.raises(LookupError):
        net.probe_from_network("no_such_network", "mock-app", 8081)


def test_prod_like_fixture_serves_prod_mode_and_tears_down_separately(prod_like, stack):
    assert prod_like.project == f"{stack.project}-prod" and prod_like.project != stack.project
    assert httpx.post(prod_like.url + "/__test__/reset", timeout=30).status_code == 404
    assert httpx.post(prod_like.url + "/__test__/reset", headers={"X-Test-Token": stack.env["MOCK_TEST_TOKEN"]},
                      timeout=30).status_code == 404
    assert httpx.get(prod_like.url + "/app/login", timeout=30).status_code == 200
    # a distinct host port from the test stack's mock-app, and no test override services (no tap, no tracer-edge)
    assert prod_like.url != "http://" + stack.host_port("mock-app:8081")
    services = prod_like.run("ps", "--format", "{{.Service}}").stdout.split()
    assert set(services) == {"mock-app", "mock-db"}, services
