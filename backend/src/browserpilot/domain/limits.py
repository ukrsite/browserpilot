"""Run limits (architecture 4.3, 11.1): pure checks. Defaults are the FR-6 / FR-49 values.

``finish`` as step 40 is allowed because the step limit is checked *before each model call* on the
count of rows already recorded; a 41st proposal is therefore never requested. Approval wait is
excluded from the wall clock. The counters themselves are maintained by the orchestrator (S7a);
enforcement wiring is S7b.
"""

from __future__ import annotations

from dataclasses import dataclass

from browserpilot.contracts.reasons import FailureReason
from browserpilot.domain.state_machine import resolve_failure_code


@dataclass(frozen=True)
class Limits:
    max_steps: int = 40
    max_wall_clock_seconds: int = 600
    max_consecutive_failures: int = 3
    approval_timeout_seconds: int = 1800
    max_agent_requested_approvals: int = 3


def effective_elapsed_s(*, now_s: float, started_s: float, approval_wait_s: float) -> float:
    """``now - started_at - approval_wait_seconds`` (never negative)."""
    return max(0.0, now_s - started_s - approval_wait_s)


def step_limit_exceeded(step_count: int, limits: Limits) -> bool:
    """True when a further proposal must not be requested (``step_count`` rows already recorded)."""
    return step_count >= limits.max_steps


def time_limit_exceeded(elapsed_s: float, limits: Limits) -> bool:
    return elapsed_s > limits.max_wall_clock_seconds


def remaining_wall_clock_ms(elapsed_s: float, limits: Limits) -> int:
    return max(0, round((limits.max_wall_clock_seconds - elapsed_s) * 1000))


def consecutive_failures_reached(consecutive_failures: int, limits: Limits) -> bool:
    return consecutive_failures >= limits.max_consecutive_failures


def check_limits(
    *,
    step_count: int,
    elapsed_s: float,
    consecutive_failures: int,
    mock_app_only: bool,
    limits: Limits,
) -> FailureReason | None:
    """Ranks 9 to 12 of the precedence table, evaluated together at the top of the loop.

    ``mock_app_only`` is true when every failure counted in the current consecutive-failure run has
    ``error_class`` ``app_unreachable`` or ``app_5xx``.
    """
    held: list[FailureReason] = []
    if time_limit_exceeded(elapsed_s, limits):
        held.append(FailureReason.TIME_LIMIT_EXCEEDED)
    if step_limit_exceeded(step_count, limits):
        held.append(FailureReason.STEP_LIMIT_EXCEEDED)
    if consecutive_failures_reached(consecutive_failures, limits):
        held.append(
            FailureReason.MOCK_APP_ERROR
            if mock_app_only
            else FailureReason.CONSECUTIVE_FAILURES_EXCEEDED
        )
    return resolve_failure_code(held) if held else None
