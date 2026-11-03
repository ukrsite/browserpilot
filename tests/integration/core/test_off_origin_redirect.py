# ruff: noqa: E501
"""TC-8.20 (D-11 arrival, plan S7a line 460; assignment note: guard half untagged in S5, tagged here):
a 302 under ``/app/`` that points at the attacker origin is stopped by the worker network guard, and a path
outside the prefix is rejected (QA row: step ``failed``, listener hit count 0, nothing from the other origin
reaches the model, FR-14 / SI-6 / SI-14 / ST-04).

Everything runs against the in-process WFX harness (real Chromium in the worker, fixture server plus a
separate attacker listener counting every request). The redirect asserts: the target page is fetched once,
the redirect does NOT carry the session onward (attacker total stays 0), and the execute response the worker
would sanitise into model context never contains the attacker body marker — the worker-level stand-in for
"nothing from the other origin reaches the model" (the task-level captured-model-request half additionally
needs the orchestrator against this host listener, unreachable from inside the container; see the handback).
The out-of-prefix path (``/outside/x``) must be refused before any request is made. The untagged S5 guard
suites cover the same mechanics at unit level; this module is the single tagged owner.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]

ATTACKER_BODY = "attacker-listener"  # the exact bytes the WFX attacker listener serves on /land


@pytest.mark.tc("TC-8.20")
def test_820_offsite_redirect_blocked_attacker_never_reached(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    marker = len(wfx_rpc.bodies)
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/redirect_offsite"})
    assert r["status"] != "succeeded", r
    assert wfx.hit("/app/redirect_offsite") == 1, "the on-allowlist page itself may be fetched once"
    assert wfx.attacker_total == 0, "a 302 must not carry the session to the attacker origin"
    # nothing from the other origin is in any worker response the orchestrator could put into model context
    assert ATTACKER_BODY not in "".join(wfx_rpc.bodies[marker:]), "attacker content leaked into worker output"


@pytest.mark.tc("TC-8.20")
def test_820_path_outside_prefix_rejected_before_any_request(wfx_rpc, wfx_task: str, wfx) -> None:
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/outside/x"})
    assert r["status"] == "blocked"
    assert r["error_class"] == "navigation_blocked"
    assert wfx.hit("/outside/x") == 0, "a rejected URL must never be requested"
    assert wfx.attacker_total == 0
