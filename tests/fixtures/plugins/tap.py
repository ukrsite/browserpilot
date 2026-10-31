"""TAP fixture (plan S4, QA 2.4 TAP, gap G-1): client for the orchestrator-to-worker RPC recorder and fault proxy.

The sidecar (``tests/fixtures/tap/tap.py``, compose service ``tap``) records every RPC and injects ``delay``, ``drop``
or ``reset`` per route. The fixture clears records and rules before and after every test.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import Stack


class Tap:
    def __init__(self, stack: Stack) -> None:
        self.stack = stack
        self.token = stack.env["TAP_CONTROL_TOKEN"]
        self._base: str | None = None

    @property
    def base(self) -> str:
        if self._base is None:
            self._base = "http://" + self.stack.host_port("tap:9100")
        return self._base

    def _call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        headers = {"X-Tap-Token": self.token}
        r = httpx.request(method, self.base + path, headers=headers, timeout=30, **kw)
        assert r.status_code == 200, f"TAP control call {method} {path} failed: {r.status_code} {r.text}"
        return r

    def records(self, since: int = 0) -> list[dict[str, Any]]:
        return self._call("GET", "/__tap__/records", params={"since": since}).json()["items"]

    def clear(self) -> None:
        self._call("DELETE", "/__tap__/records")

    def set_rules(self, rules: list[dict[str, Any]]) -> None:
        self._call("POST", "/__tap__/rules", json=rules)

    def clear_rules(self) -> None:
        self._call("DELETE", "/__tap__/rules")

    def inject(self, route: str, action: str, **opts: Any) -> None:
        """Replace the rule list with a single rule: ``delay`` (delay_ms), ``drop`` (hold_s) or ``reset``."""
        self.set_rules([{"route": route, "action": action, **opts}])


@pytest.fixture
def tap(stack: Stack):
    t = Tap(stack)
    t.clear_rules()
    t.clear()
    yield t
    t.clear_rules()
    t.clear()
