import itertools

import pytest
from browserpilot.contracts.reasons import FailureReason as R
from browserpilot.contracts.reasons import TaskStatus as S
from browserpilot.contracts.reasons import pick_failure_reason
from browserpilot.domain.state_machine import (
    LEGAL_EDGES,
    TERMINAL,
    IllegalTransition,
    check_transition,
    is_legal,
)

pytestmark = pytest.mark.unit


def test_failure_reason_catalogue_has_19_codes() -> None:
    assert len(R) == 19


def test_legal_edge_count_matches_fr2() -> None:
    assert len(LEGAL_EDGES) == 13


@pytest.mark.parametrize("src", sorted(TERMINAL))
def test_no_transition_out_of_terminal(src: S) -> None:
    for dst, reason in itertools.product(S, [None, *R]):
        assert not is_legal(src, dst, reason)


def test_every_non_listed_edge_is_illegal() -> None:
    for src, dst in itertools.product(S, S):
        if (src, dst) in LEGAL_EDGES:
            continue
        for reason in [None, *R]:
            assert not is_legal(src, dst, reason)


@pytest.mark.parametrize(
    ("src", "dst"),
    [(S.PENDING, S.RUNNING), (S.RUNNING, S.AWAITING_APPROVAL), (S.RUNNING, S.VERIFYING),
     (S.AWAITING_APPROVAL, S.RUNNING), (S.VERIFYING, S.SUCCEEDED), (S.RUNNING, S.CANCELLED)],
)  # fmt: skip
def test_non_failed_edges_forbid_reason(src: S, dst: S) -> None:
    assert is_legal(src, dst)
    assert not is_legal(src, dst, R.PLAN_EXHAUSTED)


def test_failed_edge_requires_reason() -> None:
    assert not is_legal(S.RUNNING, S.FAILED)
    assert is_legal(S.RUNNING, S.FAILED, R.STEP_LIMIT_EXCEEDED)


def test_pending_failed_only_extraction_codes() -> None:
    legal = {r for r in R if is_legal(S.PENDING, S.FAILED, r)}
    assert legal == {R.INSUFFICIENT_TASK_DETAILS, R.UNSUPPORTED_REQUEST, R.MODEL_PROVIDER_ERROR,
                     R.INFRASTRUCTURE_UNAVAILABLE}  # fmt: skip


def test_running_failed_excludes_event_bound_codes() -> None:
    illegal = {r for r in R if not is_legal(S.RUNNING, S.FAILED, r)}
    assert illegal == {R.VERIFICATION_FAILED, R.APPROVAL_REJECTED, R.APPROVAL_EXPIRED,
                       R.UNSUPPORTED_REQUEST, R.INSUFFICIENT_TASK_DETAILS}  # fmt: skip


def test_awaiting_failed_codes() -> None:
    legal = {r for r in R if is_legal(S.AWAITING_APPROVAL, S.FAILED, r)}
    assert legal == {R.APPROVAL_REJECTED, R.APPROVAL_EXPIRED, R.WORKER_INTERRUPTED,
                     R.AUDIT_WRITE_FAILED, R.INFRASTRUCTURE_UNAVAILABLE}  # fmt: skip


def test_verifying_failed_only_verification_failed() -> None:
    assert {r for r in R if is_legal(S.VERIFYING, S.FAILED, r)} == {R.VERIFICATION_FAILED}


def test_check_transition_raises() -> None:
    with pytest.raises(IllegalTransition):
        check_transition(S.PENDING, S.VERIFYING)
    check_transition(S.PENDING, S.RUNNING)


def test_precedence_picks_ranked_first() -> None:
    assert pick_failure_reason({R.PLAN_EXHAUSTED, R.WORKER_INTERRUPTED}) is R.WORKER_INTERRUPTED
    assert (
        pick_failure_reason({R.MOCK_APP_ERROR, R.CONSECUTIVE_FAILURES_EXCEEDED}) is R.MOCK_APP_ERROR
    )
    assert (
        pick_failure_reason({R.APPROVAL_REJECTED, R.TIME_LIMIT_EXCEEDED}) is R.TIME_LIMIT_EXCEEDED
    )
    assert pick_failure_reason({R.APPROVAL_REJECTED}) is R.APPROVAL_REJECTED
