# ruff: noqa: E501
"""ST-06: profile-loader SSRF refusals and the worker's unreachable-from-anywhere posture (QA TC-S.06).

The profile loader must reject every hostile origin shape before a process can boot with it: ``file:`` and other
non-http schemes, URL userinfo, hosts outside the per-process allowlist, the cloud-metadata link-local address
(169.254.169.254), IPv6 loopback literals, and out-of-range ports (0, >65535). The loader is shared by every
process that touches profiles (orchestrator boot, worker ``create_app``, admin ``sync-profiles``), so a refusal
test on the loader plus a boot test on the worker's app factory covers "each process refuses to start"; the
orchestrator/CLI call the same function on the same path. The NET half runs against the live stack: the worker
container can reach the internet, Postgres, the api and the verification mock on NO route.
"""

from __future__ import annotations

import pytest
from browserpilot.profiles.loader import ProfileError, parse_profiles

from tests.fixtures.plugins.base import ROOT
from tests.fixtures.plugins.net import Net

pytestmark = [pytest.mark.sec]

_BASE = (ROOT / "config" / "profiles.yaml").read_text(encoding="utf-8")
_REAL_ORIGIN = "http://mock-app:8081"

HOSTILE = [
    "file:///etc/passwd",
    "http://user:pass@mock-app:8081",
    "http://evil.example:8081",
    "http://169.254.169.254:8081",
    "http://[::1]:8081",
    "gopher://mock-app:8081",
    "http://mock-app:0",
    "http://mock-app:70000",
]


def _with_origin(origin: str) -> str:
    return _BASE.replace(_REAL_ORIGIN, origin)


@pytest.mark.unit
@pytest.mark.tc("TC-S.06")
@pytest.mark.parametrize("origin", HOSTILE, ids=lambda o: o[:40])
def test_loader_rejects_hostile_origins(origin: str) -> None:
    with pytest.raises(ProfileError):
        parse_profiles(_with_origin(origin), {"mock-app"})


@pytest.mark.unit
@pytest.mark.tc("TC-S.06")
def test_worker_create_app_refuses_to_boot_on_a_hostile_profile(tmp_path) -> None:
    from browserpilot.worker.settings import WorkerSettings

    bad = tmp_path / "profiles.yaml"
    bad.write_text(_with_origin("http://169.254.169.254:8081"), encoding="utf-8")
    settings = WorkerSettings(rpc_token="x" * 24, profiles_file=str(bad), profile_host_allowlist="mock-app")
    from browserpilot.worker.main import create_app

    with pytest.raises(ProfileError):
        create_app(settings)


@pytest.mark.con
@pytest.mark.tc("TC-S.06")
def test_all_profile_consuming_boots_share_the_loader() -> None:
    """C10-adjacent static check: every startup that reads profiles goes through ``load_profiles``."""
    import ast

    sites = {
        "orchestrator/main.py": "load_profiles",
        "worker/main.py": "load_profiles",
        "admin/cli.py": "load_profiles",
    }
    backend = ROOT / "backend" / "src" / "browserpilot"
    for rel, fn in sites.items():
        names = {n.id for node in ast.walk(ast.parse((backend / rel).read_text(encoding="utf-8")))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) for n in [node.func]}
        assert fn in names, f"{rel} no longer calls {fn}"


@pytest.mark.tc("TC-S.06")
def test_worker_reaches_nothing_it_should_not(net: Net) -> None:
    """No internet (TEST-NET), no database, no api, no verification mock from inside TB2."""
    assert net.tcp_connect("browser-worker", "192.0.2.1", 443, timeout=2) is False
    assert net.tcp_connect("browser-worker", "postgres", 5432, timeout=2) is False
    assert net.tcp_connect("browser-worker", "api", 8000, timeout=2) is False
    assert net.tcp_connect("browser-worker", "mock-verify", 8082, timeout=2) is False
