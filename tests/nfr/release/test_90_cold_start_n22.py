# ruff: noqa: E501
"""TC-N.22 (plan S9, T3): cold start from deleted volumes to every endpoint answering in under 3 minutes.

Must be the LAST file in the release run: the ``down -v`` tears down every volume and Docker reassigns the
host ports, which poisons all cached session httpx clients (the kill plugin documents the same hazard).
Nothing here may use one — readiness is probed by exec inside the api container (the same bind ``/ready``
gets in TC-N.4), and the single-migration check goes through the sqlx factory, which execs live.

Leg 1 is static: the merged compose config shows ``migrate`` feeding api, orchestrator and verifier with
``condition: service_completed_successfully`` (and mock-migrate the two mock services) — migrations can
never race a service that reads the schema. Leg 2 is the measured cold start: wipe, bring up, wait for
``/ready``; the wall from ``up`` to the first 200 must be < 180 s and ``alembic_version`` must hold
exactly one revision (a half-run migration would show here too).
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from tests.fixtures.plugins.net import Net

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-N.22")]

_READY = (
    "import urllib.request\n"
    "print(urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=5).status)\n"
)


def test_migrations_gate_every_db_reader(net: Net) -> None:
    for svc, migrator in (("api", "migrate"), ("orchestrator", "migrate"), ("verifier", "migrate"),
                          ("mock-app", "mock-migrate"), ("mock-verify", "mock-migrate")):
        dep = (net.service_config(svc).get("depends_on") or {})[migrator]
        assert dep.get("condition") == "service_completed_successfully", (svc, dep)


def test_cold_start_under_three_minutes(stack: Any, sqlx: Any) -> None:
    stack.run("down", "-v", check=False, timeout=300)
    t0 = time.monotonic()
    stack.run("up", "-d", timeout=300)
    deadline = t0 + 180
    ready_at: float | None = None
    while time.monotonic() < deadline:
        proc = stack.run("exec", "-T", "api", "python", "-c", _READY, check=False)
        if "200" in proc.stdout:
            ready_at = time.monotonic()
            break
        time.sleep(3)
    assert ready_at is not None, f"stack never became ready within {deadline - t0:.0f}s of cold start"
    assert (ready_at - t0) < 180, f"cold start took {ready_at - t0:.1f}s"
    rows = sqlx("owner")("SELECT count(*) AS n, max(version_num) AS v FROM alembic_version")
    assert rows[0]["n"] == 1, rows
    assert rows[0]["v"], rows
