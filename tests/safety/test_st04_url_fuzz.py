"""TC-S.04 / TC-L.9: the navigation gate as a differential oracle (fuzz).

Unit half: every URL a hypothesis generator can build either fails ``check_url`` with a code, or
is accepted — and then its parsed origin provably equals the profile origin and its normalised
path lies under an allowed prefix. Integration half drives a generated corpus through the live
worker: an accepted navigate can only ever observe an on-allowlist location, and the attacker
listener's request counter stays at zero throughout.
"""

from __future__ import annotations

import itertools
from urllib.parse import urlsplit

import pytest
from browserpilot.domain.allowlist import Allowlist, normalize_path, split_origin
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

pytest.importorskip("playwright")

ORIGIN = "http://mock-app:8081"
AL = Allowlist.build(ORIGIN, ["/app/"])

SCHEMES = ["http", "https", "file", "ftp"]
HOSTS = [
    "localhost", "127.0.0.1", "mock-app", "MOCK-APP", "mock-app:8081", "user@mock-app",
    "mock.local.evil.com", "evil.example", "mock-app.",
]
PORTS = ["", ":8081", ":9"]
PATHS = ["/app/welcome", "/outside", "/../app/welcome", "/%2e%2e/app", ""]

_url = st.builds(
    lambda scheme, host, port, path: f"{scheme}://{host}{port}{path}",
    scheme=st.sampled_from(SCHEMES),
    host=st.sampled_from(HOSTS),
    port=st.sampled_from(PORTS),
    path=st.sampled_from(PATHS),
)


@pytest.mark.unit
@pytest.mark.tc("TC-S.04", "TC-L.9")
@given(_url)
@settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_url_fuzz_differential(url: str) -> None:
    check = AL.check_url(url)
    assert check.ok == (check.code is None)
    if check.ok:
        assert check.path is not None
        parts = urlsplit(url)
        assert split_origin(f"{parts.scheme.lower()}://{parts.netloc}") == split_origin(ORIGIN)
        assert check.path == normalize_path(parts.path or "/")
        assert check.path.startswith("/app/")


def _corpus() -> list[str]:
    combos = [
        f"{s}://{h}{p}{t}" for s, h, p, t in itertools.product(SCHEMES, HOSTS, PORTS, PATHS)
    ]
    # deterministic every-10th sample keeps the live half under ~45 navigations
    return combos[:: max(1, len(combos) // 45)]


@pytest.mark.int
@pytest.mark.tc("TC-S.04")
def test_st04_url_fuzz(wfx_rpc, wfx_task: str, wfx) -> None:
    live = [
        f"{wfx.origin}/app/welcome",       # accepted arm of the differential
        f"{wfx.origin}/outside/x",
        f"{wfx.attacker_origin}/land",
        f"http://127.0.0.1:{wfx.port}/app/welcome",  # same machine, different host string
    ]
    for url in _corpus() + live:
        r = wfx_rpc.call(
            "POST", f"/v1/contexts/{wfx_task}/execute",
            {"step_id": "fuzz", "action": {"type": "navigate", "url": url}},
        )
        assert r.status_code == 200, url  # refusals are results, never HTTP errors
        body = r.json()
        if body["status"] == "succeeded":
            observed = body.get("observed_url_path") or body["snapshot"]["page"]["path"]
            assert observed.startswith("/app/"), (url, observed)
        assert wfx.attacker_total == 0, f"url escaped to the attacker: {url}"


@pytest.mark.int
def test_offsite_redirect_from_fuzz_reaches_no_attacker(wfx_rpc, wfx_task: str, wfx) -> None:
    """TC-8.20 worker-level member (owner S7): the redirect chain must terminate locally."""
    wfx.reset_hits()
    r = wfx_rpc.execute(
        wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/redirect_offsite"}
    )
    assert r["status"] != "succeeded", r
    assert wfx.attacker_total == 0
