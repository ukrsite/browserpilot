"""TC-F.1, TC-F.2 (FR-58, SI-16, AC-30) plus the limits module (architecture 4.3, 11.1)."""

from __future__ import annotations

from itertools import combinations, permutations

import pytest
from browserpilot.contracts.reasons import FailureReason as R
from browserpilot.domain import limits
from browserpilot.domain.state_machine import (
    EVENT_BOUND_CODES,
    RANKED_CODES,
    precedence_rank,
    resolve_failure_code,
)

pytestmark = pytest.mark.unit

RANKED = [
    R.WORKER_INTERRUPTED, R.AUDIT_WRITE_FAILED, R.HUMAN_INTERVENTION_REQUIRED, R.LOGIN_FAILED,
    R.APPROVAL_PAYLOAD_MISMATCH, R.MODEL_PROVIDER_ERROR, R.AMBIGUOUS_CUSTOMER,
    R.INFRASTRUCTURE_UNAVAILABLE, R.TIME_LIMIT_EXCEEDED, R.STEP_LIMIT_EXCEEDED, R.MOCK_APP_ERROR,
    R.CONSECUTIVE_FAILURES_EXCEEDED, R.PLAN_EXHAUSTED,
]  # fmt: skip
EVENT = [
    R.APPROVAL_REJECTED, R.APPROVAL_EXPIRED, R.AGENT_CANNOT_COMPLETE, R.VERIFICATION_FAILED,
    R.UNSUPPORTED_REQUEST, R.INSUFFICIENT_TASK_DETAILS,
]  # fmt: skip


@pytest.mark.tc("TC-F.1")
def test_tables_match_the_architecture() -> None:
    assert list(RANKED_CODES) == RANKED
    assert set(EVENT_BOUND_CODES) == set(EVENT)
    assert len(RANKED) == 13 and len(EVENT) == 6
    assert set(RANKED) | set(EVENT) | {R.APPROVAL_PAYLOAD_MISMATCH} <= set(R)
    assert [precedence_rank(c) for c in RANKED] == list(range(1, 14))


@pytest.mark.tc("TC-F.1")
def test_all_78_pairs_both_orders_lowest_rank_wins() -> None:
    pairs = list(combinations(RANKED, 2))
    assert len(pairs) == 78
    for lo, hi in pairs:  # RANKED is in rank order, so lo has the lower rank number
        assert resolve_failure_code([lo, hi]) is lo
        assert resolve_failure_code([hi, lo]) is lo
        assert resolve_failure_code({hi, lo}) is lo
    assert len(list(permutations(RANKED, 2))) == 156  # both argument orders


@pytest.mark.tc("TC-F.1")
def test_full_set_evaluation_exactly_one_code_order_independent() -> None:
    for i in range(len(RANKED)):
        subset = RANKED[i:]
        assert resolve_failure_code(subset) is RANKED[i]
        assert resolve_failure_code(list(reversed(subset))) is RANKED[i]
        assert resolve_failure_code(subset + subset) is RANKED[i]  # duplicates are harmless
    assert resolve_failure_code(RANKED) is R.WORKER_INTERRUPTED


@pytest.mark.tc("TC-F.1")
def test_empty_candidate_set_is_an_error_and_unknown_is_not_ranked() -> None:
    with pytest.raises(ValueError):
        resolve_failure_code([])
    with pytest.raises(ValueError):
        precedence_rank(R.APPROVAL_REJECTED)


@pytest.mark.tc("TC-F.2")
def test_event_bound_alone_wins_only_when_no_ranked_condition() -> None:
    for code in EVENT:
        assert resolve_failure_code([code]) is code


@pytest.mark.tc("TC-F.2")
def test_ranked_beats_every_event_bound_78_combinations() -> None:
    combos = [(e, r) for e in EVENT for r in RANKED]
    assert len(combos) == 78
    for e, r in combos:
        assert resolve_failure_code([e, r]) is r
        assert resolve_failure_code([r, e]) is r
        assert resolve_failure_code({e, r}) is r


@pytest.mark.tc("TC-F.2")
def test_two_event_bound_codes_together_are_a_programming_error() -> None:
    with pytest.raises(ValueError):
        resolve_failure_code([R.APPROVAL_REJECTED, R.APPROVAL_EXPIRED])


# ---- limits (architecture 4.3 / 11.1), asserted without a tc tag: TC-4.3, 17.2 belong to S7b ----


def test_step_limit_allows_finish_as_step_40_but_not_a_41st_request() -> None:
    lim = limits.Limits()
    assert limits.step_limit_exceeded(39, lim) is False  # the 40th proposal may be requested
    assert limits.step_limit_exceeded(40, lim) is True  # a 41st proposal is not requested


def test_wall_clock_excludes_approval_wait() -> None:
    lim = limits.Limits()
    assert limits.effective_elapsed_s(now_s=700, started_s=0, approval_wait_s=150) == 550
    assert limits.time_limit_exceeded(550, lim) is False
    assert limits.time_limit_exceeded(600, lim) is False  # strictly greater
    assert limits.time_limit_exceeded(600.001, lim) is True
    assert limits.remaining_wall_clock_ms(550, lim) == 50_000
    assert limits.remaining_wall_clock_ms(900, lim) == 0


def test_check_limits_uses_the_precedence_table() -> None:
    lim = limits.Limits()
    ok = limits.check_limits(step_count=5, elapsed_s=10, consecutive_failures=0, mock_app_only=False, limits=lim)
    assert ok is None
    assert limits.check_limits(step_count=40, elapsed_s=10, consecutive_failures=0, mock_app_only=False, limits=lim) is R.STEP_LIMIT_EXCEEDED
    assert limits.check_limits(step_count=5, elapsed_s=601, consecutive_failures=0, mock_app_only=False, limits=lim) is R.TIME_LIMIT_EXCEEDED
    assert limits.check_limits(step_count=40, elapsed_s=601, consecutive_failures=3, mock_app_only=False, limits=lim) is R.TIME_LIMIT_EXCEEDED
    assert limits.check_limits(step_count=40, elapsed_s=10, consecutive_failures=3, mock_app_only=False, limits=lim) is R.STEP_LIMIT_EXCEEDED
    assert limits.check_limits(step_count=5, elapsed_s=10, consecutive_failures=3, mock_app_only=False, limits=lim) is R.CONSECUTIVE_FAILURES_EXCEEDED
    assert limits.check_limits(step_count=5, elapsed_s=10, consecutive_failures=3, mock_app_only=True, limits=lim) is R.MOCK_APP_ERROR
    assert limits.check_limits(step_count=5, elapsed_s=10, consecutive_failures=2, mock_app_only=True, limits=lim) is None


def test_defaults_match_architecture() -> None:
    lim = limits.Limits()
    assert (lim.max_steps, lim.max_wall_clock_seconds, lim.max_consecutive_failures) == (40, 600, 3)
    assert (lim.approval_timeout_seconds, lim.max_agent_requested_approvals) == (1800, 3)
