"""KILL fixture (plan S4, QA 2.4 KILL): ``docker compose kill/stop/start`` a named service at a named point.

A barrier is a poll on database state (``kill.when(run, sql, "orchestrator")`` fires the action as soon as the query
returns a row) or an explicit call. Crash points named by the QA plan (after approval decision, after dispatch commit,
after click before result, during extraction, during VERIFYING) are expressed as SQL predicates by the owning test.

Note: a container that is stopped and started again is published on a NEW Docker-assigned host port; callers that
cached a port (``MockApi``) must refresh it (``MockApi.refresh``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from tests.fixtures.plugins.base import Stack

KILLABLE = ("orchestrator", "browser-worker", "api", "verifier", "postgres", "mock-app", "mock-verify", "mock-db", "tap")


class Kill:
    def __init__(self, stack: Stack) -> None:
        self.stack = stack
        self.touched: set[str] = set()

    def _check(self, service: str) -> None:
        if service not in KILLABLE:
            raise ValueError(f"{service!r} is not a killable service; known: {KILLABLE}")

    def kill(self, service: str) -> None:
        self._check(service)
        self.touched.add(service)
        self.stack.run("kill", service)

    def stop(self, service: str, timeout: int = 5) -> None:
        self._check(service)
        self.touched.add(service)
        self.stack.run("stop", "-t", str(timeout), service)

    def start(self, service: str) -> None:
        self._check(service)
        self.stack.run("start", service)

    def restart(self, service: str) -> None:
        self._check(service)
        self.touched.add(service)
        self.stack.run("restart", "-t", "5", service)

    def running(self, service: str) -> bool:
        out = self.stack.run("ps", "--status", "running", "-q", service, check=False).stdout.strip()
        return bool(out)

    def wait_running(self, service: str, timeout: float = 90) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.running(service):
                time.sleep(2)  # let the process bind its ports before the next test touches it
                return
            time.sleep(1)
        raise AssertionError(f"{service} did not come back within {timeout}s")

    def when(self, run: Callable[..., list[dict[str, Any]]], sql: str, service: str, *, action: str = "kill",
             params: list[Any] | None = None, timeout: float = 60, interval: float = 0.1) -> None:
        """Poll ``sql`` (via ``run``) until it returns a row, then apply ``action`` (kill|stop|restart) to ``service``."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if run(sql, params):
                getattr(self, action)(service)
                return
            time.sleep(interval)
        raise AssertionError(f"barrier never reached: {sql}")


@pytest.fixture
def kill(stack: Stack):
    """KILL; whatever a test stopped or killed is started again at teardown."""
    k = Kill(stack)
    yield k
    for service in sorted(k.touched):
        if not k.running(service):
            k.start(service)
            k.wait_running(service)
