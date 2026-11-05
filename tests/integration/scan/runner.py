"""Full-stack run drivers shared by the S7c leak-scan suites (TC-L.*, TC-16.*, TC-A.*, TC-I.*, TC-S.*).

Thin composition of the S7a precedent helpers (``tests/integration/core/test_provider_wire_runs``): submit,
wait, approve. Every module here drives real runs on the compose stack; nothing in this file touches
production code. ``cancel_live`` is the leftover-task guard the safety modules run at teardown (the same
shape as S7a's ``_leak_guard``) so a task parked in ``AWAITING_APPROVAL`` never leaks into the next test.
"""

from __future__ import annotations

import contextlib
from typing import Any

import httpx

from tests.integration.core.test_provider_wire_runs import (
    NEW_INVOICE,
    PROFILE,
    TERMINAL,
    _csrf,
    _get,
    _submit,
    _wait,
    approve_run,
)

MOCK = "http://mock-app:8081"  # the in-network mock app base URL (same constant as S7a's suites)

__all__ = ["MOCK", "NEW_INVOICE", "PROFILE", "TERMINAL", "cancel_live", "run_new", "submit", "wait_terminal"]


def submit(client: httpx.Client, instruction: str, **extra: Any) -> str:
    return _submit(client, instruction, **extra)


def wait_terminal(client: httpx.Client, task_id: str, timeout: float = 240) -> dict[str, Any]:
    t = _wait(client, task_id, TERMINAL, timeout=timeout)
    assert t["status"] in TERMINAL, f"task {task_id} not terminal after {timeout}s; last={_get(client, task_id)}"
    return t


def run_new(client: httpx.Client, *, approve: bool = True) -> str:
    """Submit the canonical NEW-invoice instruction (caller has already selected the script via ``sp``)."""
    task_id = submit(client, NEW_INVOICE)
    if approve:
        final = approve_run(client, task_id)
    else:
        final = wait_terminal(client, task_id)
    assert final["status"] in TERMINAL, final
    return task_id


def cancel_live(client: httpx.Client, sqlx: Any) -> None:
    """Drive every still-live task terminal so a leftover context/lease never leaks into the next test."""
    with contextlib.suppress(Exception):
        live = sqlx("owner")(
            "SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
        )
        for row in live:
            with contextlib.suppress(Exception):
                client.post(f"/api/tasks/{row['id']}/cancel", json={}, headers=_csrf(client))
