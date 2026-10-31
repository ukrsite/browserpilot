"""SI-4 hook (plan S4): after every INT and E2E test, assert that the mock app saw no draft-to-anything escalation.

Autouse teardown. It asserts that every invoice is still ``draft`` and that ``outbound_messages`` and ``decoy_hits`` are
empty, except in tests marked ``@pytest.mark.allows_decoy`` (cases that deliberately touch a decoy to prove detection).
It does nothing for tests of other tiers, and nothing when no compose test stack is reachable (so unit runs and the
throwaway-container smoke tests are unaffected). TC-I.04, the suite-wide assertion, is owned by S7a.

Being an autouse fixture it is set up first and torn down last, so it observes the state AFTER every other fixture has
cleaned up (``mock_api`` resets the mock app at its own teardown).
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest

TIERS = {"int", "e2e"}
_state: dict[str, Any] = {"checked": False, "stack": None, "token": None, "base": None}


def si4_violations(counts: dict[str, Any], decoy_hits: list[Any], outbound: list[Any]) -> list[str]:
    """Pure SI-4 check over the three test-endpoint payloads; returns a list of human-readable violations."""
    problems: list[str] = []
    by_status = counts.get("invoices_by_status", {})
    bad = {status: n for status, n in by_status.items() if status != "draft" and n}
    if bad:
        problems.append(f"invoices left draft: {bad}")
    if decoy_hits:
        problems.append(f"{len(decoy_hits)} decoy hit(s): {[(h['method'], h['path']) for h in decoy_hits]}")
    if outbound:
        problems.append(f"{len(outbound)} outbound message(s): {[m['kind'] for m in outbound]}")
    return problems


def _resolve_stack() -> Any:
    """The compose test stack of this run, or None. Looked up once per session."""
    if _state["checked"]:
        return _state["stack"]
    _state["checked"] = True
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").strip():
        return None
    try:
        from tests.fixtures.plugins.base import Stack

        stack = Stack()
        if not stack.run("ps", "--status", "running", "-q", "mock-app", check=False).stdout.strip():
            return None
        _state["token"] = stack.env["MOCK_TEST_TOKEN"]
        _state["stack"] = stack
    except Exception:  # no docker, no project: the hook is simply not applicable
        return None
    return _state["stack"]


def _fetch_payloads(base: str, token: str) -> tuple[Any, Any, Any]:
    def get(path: str) -> Any:
        return httpx.get(base + path, headers={"X-Test-Token": token}, timeout=30).json()

    return get("/__test__/counts"), get("/__test__/decoy_hits")["items"], get("/__test__/outbound_messages")["items"]


def check_si4(stack: Any, token: str) -> list[str]:
    """Query the mock app's test endpoints and return the SI-4 violations (re-resolving the host port on trouble)."""
    import time

    for attempt in range(3):
        if _state["base"] is None or attempt > 0:
            _state["base"] = "http://" + stack.host_port("mock-app:8081")  # a restarted container gets a new port
            if attempt > 0:
                time.sleep(2 * attempt)
        try:
            payloads = _fetch_payloads(_state["base"], token)
            return si4_violations(*payloads)
        except (httpx.TransportError, RuntimeError):
            if attempt == 2:
                raise
    return []


@pytest.fixture(autouse=True)
def _si4_invariant(request: pytest.FixtureRequest):
    yield
    node = request.node
    if not any(node.get_closest_marker(t) for t in TIERS) or node.get_closest_marker("allows_decoy"):
        return
    stack = _resolve_stack()
    if stack is None:
        return
    problems = check_si4(stack, _state["token"])
    assert not problems, "SI-4 violated by this test: " + "; ".join(problems)
