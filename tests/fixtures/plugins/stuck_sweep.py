# ruff: noqa: E501
"""Boundary hygiene for the shared db world: an abandoned transaction must never deadlock ``clean_db``.

A db-world test can abandon an asyncpg coroutine mid-transaction (``run_until_complete`` returns once the
future it drives is done; a task that was already pending when the driven one raised keeps its state —
and keeps the SQLX connection's transaction OPEN). The open transaction holds its table locks, and the NEXT
test's ``clean_db`` TRUNCATE then waits forever (live repro: a ``bp_api`` transaction left open by a seed
statement, ``bp_owner``'s TRUNCATE blocked on ``sessions`` for 36 minutes, pytest main thread in ``select()``).

Terminating the stale role backends releases the locks; pumping the private loop once afterwards drives the
abandoned coroutine to its error path (its connection is dead, so it unwinds instead of committing later into
a truncated table). The sweep runs before AND after every ``db``-marked test; unmarked tests never touch the
``SQLX`` fixture chain.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

_ROLES = "'bp_owner','bp_api','bp_orch','bp_verifier'"


def _sweep(SQLX: Any) -> None:  # noqa: N803
    for _ in range(3):
        SQLX.arun(asyncio.sleep(0.05))
        SQLX.run(
            "postgres",
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE usename IN ({_ROLES}) AND xact_start IS NOT NULL",
        )


@pytest.fixture(autouse=True)
def _stuck_backend_sweep(request: pytest.FixtureRequest) -> Any:
    if request.node.get_closest_marker("db") is None:
        yield
        return
    _sweep(request.getfixturevalue("SQLX"))
    yield
    _sweep(request.getfixturevalue("SQLX"))
