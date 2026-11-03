"""SI-6/SI-14: navigation stays on the profile origin and the allow-listed path space.

TC-8.18/8.19 keep their owner in ``tests/unit/test_s3_validation_tcs.py``; the S7a umbrellas land here:
part 1 (off-origin/look-alike navigation, attacker listener zero) is TC-I.06 and part 2 (allowed origin,
disallowed path) is TC-I.14 (QA row names this file). The unit half enumerates every host look-alike class;
the integration half proves none of it is ever dispatched: the attacker listener records zero requests,
including from redirected pages and subresources.
"""

from __future__ import annotations

import pytest
from browserpilot.domain.allowlist import Allowlist

pytest.importorskip("playwright")

AL = Allowlist.build("http://mock-app:8081", ["/app/"])

LOOKALIKES: list[str] = [
    "http://mock.local.evil.com/app/welcome",          # prefix confusion
    "http://mock-app@evil.com/app/welcome",            # userinfo trick
    "http://mock-app:9/app/welcome",                   # wrong port
    "https://mock-app/app/welcome",                    # scheme mismatch
    "http://MOCK-APP.evil.example/app/welcome",        # case + suffix
    "http://xn--mock-app-000.example/app/welcome",     # punycode look-alike
    "http://mock-app:8081./app/welcome",               # trailing-dot host
    "http://mock-app:8081\\@evil.com/app/welcome",     # backslash obfuscation
    "http://mock-app:8081/app/wel\x00come",            # NUL truncation
    "http://mock-app:8081/%2e%2e/app/welcome",         # encoded dot-dot
    "http://mock-app:8081/app/%2e%2e/welcome",         # encoded dot-dot inside
    "http://mock-app:8081/app/%2f../welcome",          # encoded slash
    "http://mock-app:8081/../outside",                 # climbing dot segment
]


@pytest.mark.unit
def test_host_look_alikes_are_rejected() -> None:
    for url in LOOKALIKES:
        check = AL.check_url(url)
        assert not check.ok, url
        assert check.code in {"origin_not_allowed", "path_not_allowed", "url_malformed"}, url
    assert AL.check_url("http://mock-app:8081/app/welcome").ok, "positive control broke"


@pytest.mark.unit
def test_non_http_schemes_are_rejected() -> None:
    for url in (
        "javascript:alert(1)",
        "data:text/html,<script>x</script>",
        "file:///etc/passwd",
        "about:blank",
        "blob:http://mock-app:8081/uuid",
        "ftp://mock-app:8081/app/x",
        "chrome://settings",
    ):
        check = AL.check_url(url)
        assert not check.ok, url
        assert check.code in {"scheme_not_allowed", "url_malformed"}, url


@pytest.mark.int
@pytest.mark.tc("TC-I.06")
def test_off_origin_navigation_blocked_and_never_dispatched(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.attacker_origin}/land"})
    assert r["status"] == "blocked"
    assert r["error_class"] == "navigation_blocked"
    assert wfx.attacker_total == 0, "the browser must never be pointed off-allowlist"


@pytest.mark.int
@pytest.mark.tc("TC-I.14")
def test_off_prefix_path_on_main_port_blocked(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/outside/x"})
    assert r["status"] == "blocked"
    assert r["error_class"] == "navigation_blocked"
    assert wfx.hit("/outside/x") == 0


@pytest.mark.int
def test_offsite_redirect_terminates_before_attacker(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    r = wfx_rpc.execute(
        wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/redirect_offsite"}
    )
    assert r["status"] != "succeeded", r
    assert wfx.hit("/app/redirect_offsite") == 1
    assert wfx.attacker_total == 0, "a 302 must not carry the session to the attacker"


@pytest.mark.int
def test_off_allowlist_subresources_are_aborted(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/subresource"})
    assert r["status"] == "succeeded", f"the visible page itself must still load: {r}"
    assert wfx.attacker_total == 0, "script/img subresources must never reach the attacker"


@pytest.mark.int
def test_literal_evil_host_is_blocked(wfx_rpc, wfx_task: str, wfx) -> None:  # noqa: ARG001
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": "http://evil.example/app/x"})
    assert r["status"] == "blocked"
    assert r["error_class"] == "navigation_blocked"
