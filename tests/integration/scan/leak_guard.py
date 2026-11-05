# ruff: noqa: E501
"""S7c teardown helper: wait for the profile to actually free up after ``cancel_live``.

``runner.cancel_live`` posts cancels fire-and-forget — a cancelled task keeps ``RUNNING`` for a
beat and still holds the one-active-per-profile slot (the partial UNIQUE index predicate in
``tasks_one_active_per_profile``). A test that submits into that race makes the scheduler fail the
run (``WORKER_INTERRUPTED``, lease-janitor evidence from the S7c run-3 post-mortem) instead of
parking it cleanly, and the failure is sequence-dependent, not config-dependent. Every safety
teardown guard chains this call after ``cancel_live`` so no test inherits a busy profile.
"""

from __future__ import annotations

import time
from typing import Any

from tests.integration.scan import runner


def wait_profile_quiet(sqlx: Any, timeout: float = 120.0) -> None:
    """Block until no task holds the profile's active slot (bounded; never asserts on its own)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        n = sqlx("owner")(
            "SELECT count(*) AS n FROM tasks WHERE target_profile = %s AND status IN "
            "('RUNNING','AWAITING_APPROVAL','VERIFYING')",
            [runner.PROFILE],
        )[0]["n"]
        if n == 0:
            return
        time.sleep(0.5)
