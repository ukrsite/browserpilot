# ruff: noqa: E501
"""TC-N.1 (plan S9, T3): 200 task submissions under model load answer the API in p95 < 500 ms, zero errors.

The scripted provider is given a 5 s sleep on every ``param_extraction`` call so the orchestrator's intake
stays busy while the burst lands — the API write path is what is measured. 195 sequential POSTs plus one
5-way concurrent burst (per-thread clients, per-thread logins) = 200 tasks, all unique instructions so the
duplicate-suppression guard never answers instead of the submit path. The latency set's p95 is a hard gate
(QA: release-tier, not a G-20 soft budget). Everything submitted here is still ``PENDING`` when the test
ends (extraction is artificially slow) — PENDING → CANCELLED is a legal edge, so cleanup is the standard
``cancel_live`` sweep.
"""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import _logged_in
from tests.integration.core.test_provider_wire_runs import _csrf
from tests.integration.scan import runner

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-N.1")]

_ROOT = Path(__file__).resolve().parents[3]
_N = 195
_BURST = 5


def _p95(samples: list[float]) -> float:
    s = sorted(samples)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def test_submit_200_tasks_p95_under_500ms(
    operator_client: httpx.Client, sqlx: Any, sp: Any, edge_url: str, _origin: str, stack: Any
) -> None:
    payload = json.loads((_ROOT / "tests/fixtures/scripts/new.json").read_text())
    payload["name"] = "s9-n1-load"
    payload["faults"] = [{"sleep": 5, "purpose": "param_extraction"}]
    sp.custom(payload, name="s9-n1-load")
    latencies: list[float] = []
    errors: list[str] = []
    try:
        for i in range(_N):
            t0 = time.perf_counter()
            r = operator_client.post(
                "/api/tasks", json={"instruction": f"S9 N.1 load probe {i}"}, headers=_csrf(operator_client)
            )
            latencies.append(time.perf_counter() - t0)
            if r.status_code not in (200, 201):
                errors.append(f"seq {i}: {r.status_code} {r.text[:120]}")

        def burst(i: int) -> None:
            c = _logged_in(edge_url, _origin, "olivia", stack.env["BP_TEST_OPERATOR_PASSWORD"])
            try:
                t0 = time.perf_counter()
                r = c.post(
                    "/api/tasks",
                    json={"instruction": f"S9 N.1 load probe burst {i}"},
                    headers=_csrf(c),
                )
                with threading.Lock():
                    latencies.append(time.perf_counter() - t0)
                    if r.status_code not in (200, 201):
                        errors.append(f"burst {i}: {r.status_code} {r.text[:120]}")
            finally:
                c.close()

        threads = [threading.Thread(target=burst, args=(i,)) for i in range(_BURST)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
            assert not t.is_alive()
        assert len(latencies) == _N + _BURST
        assert errors == [], errors
        p95 = _p95(latencies)
        assert p95 < 0.5, f"submit p95 = {p95 * 1000:.0f} ms over the 500 ms release budget"
    finally:
        runner.cancel_live(operator_client, sqlx)
        sp.use("NEW")
