"""FR-2 transition table: every legal edge, with per-edge legal failure reasons."""

from __future__ import annotations

from collections.abc import Iterable
from types import MappingProxyType
from typing import Final

from browserpilot.contracts.reasons import FAILURE_PRECEDENCE
from browserpilot.contracts.reasons import FailureReason as R
from browserpilot.contracts.reasons import TaskStatus as S

TERMINAL: Final[frozenset[S]] = frozenset({S.SUCCEEDED, S.FAILED, S.CANCELLED})

LEGAL_EDGES: Final[frozenset[tuple[S, S]]] = frozenset(
    {
        (S.PENDING, S.RUNNING),
        (S.PENDING, S.FAILED),
        (S.PENDING, S.CANCELLED),
        (S.RUNNING, S.AWAITING_APPROVAL),
        (S.RUNNING, S.VERIFYING),
        (S.RUNNING, S.FAILED),
        (S.RUNNING, S.CANCELLED),
        (S.AWAITING_APPROVAL, S.RUNNING),
        (S.AWAITING_APPROVAL, S.FAILED),
        (S.AWAITING_APPROVAL, S.CANCELLED),
        (S.VERIFYING, S.SUCCEEDED),
        (S.VERIFYING, S.FAILED),
        (S.VERIFYING, S.CANCELLED),
    }
)

_RUNNING_EXCLUDED: Final[frozenset[R]] = frozenset(
    {
        R.VERIFICATION_FAILED,
        R.APPROVAL_REJECTED,
        R.APPROVAL_EXPIRED,
        R.UNSUPPORTED_REQUEST,
        R.INSUFFICIENT_TASK_DETAILS,
    }
)

FAILURE_REASONS_BY_EDGE: Final = MappingProxyType(
    {
        (S.PENDING, S.FAILED): frozenset(
            {
                R.INSUFFICIENT_TASK_DETAILS,
                R.UNSUPPORTED_REQUEST,
                R.MODEL_PROVIDER_ERROR,
                R.INFRASTRUCTURE_UNAVAILABLE,
            }
        ),
        (S.RUNNING, S.FAILED): frozenset(set(R) - _RUNNING_EXCLUDED),
        (S.AWAITING_APPROVAL, S.FAILED): frozenset(
            {
                R.APPROVAL_REJECTED,
                R.APPROVAL_EXPIRED,
                R.WORKER_INTERRUPTED,
                R.AUDIT_WRITE_FAILED,
                R.INFRASTRUCTURE_UNAVAILABLE,
            }
        ),
        (S.VERIFYING, S.FAILED): frozenset({R.VERIFICATION_FAILED}),
    }
)


class IllegalTransition(ValueError):
    """Raised for any transition outside the FR-2 table."""


def is_legal(src: S, dst: S, reason: R | None = None) -> bool:
    """True when ``src -> dst`` is in the table and (for FAILED) ``reason`` is legal on the edge.

    A reason is required exactly when ``dst`` is FAILED and forbidden otherwise.
    """
    if (src, dst) not in LEGAL_EDGES:
        return False
    if dst is S.FAILED:
        allowed = FAILURE_REASONS_BY_EDGE[(src, dst)]
        return reason is not None and reason in allowed
    return reason is None


def check_transition(src: S, dst: S, reason: R | None = None) -> None:
    if not is_legal(src, dst, reason):
        raise IllegalTransition(f"illegal transition {src.value} -> {dst.value} (reason={reason})")


# --- FR-58 / SI-16: one deterministic failure code -------------------------------------------

RANKED_CODES: Final[tuple[R, ...]] = FAILURE_PRECEDENCE  # rank 1 = index 0 (architecture 11.1)

EVENT_BOUND_CODES: Final[frozenset[R]] = frozenset(
    {
        R.APPROVAL_REJECTED,
        R.APPROVAL_EXPIRED,
        R.AGENT_CANNOT_COMPLETE,
        R.VERIFICATION_FAILED,
        R.UNSUPPORTED_REQUEST,
        R.INSUFFICIENT_TASK_DETAILS,
    }
)

_RANK: Final = MappingProxyType({code: i + 1 for i, code in enumerate(RANKED_CODES)})


def precedence_rank(code: R) -> int:
    """1-based rank of a ranked condition; event-bound codes have no rank."""
    try:
        return _RANK[code]
    except KeyError:
        raise ValueError(f"{code.value} has no precedence rank") from None


def resolve_failure_code(conditions: Iterable[R]) -> R:
    """The single code to record when several conditions hold at the same evaluation point.

    The lowest rank number wins; an event-bound code applies only when no ranked condition holds.
    Order and duplicates of ``conditions`` are irrelevant.
    """
    held = set(conditions)
    if not held:
        raise ValueError("no failure conditions to resolve")
    ranked = held & set(RANKED_CODES)
    if ranked:
        return min(ranked, key=precedence_rank)
    event = held & EVENT_BOUND_CODES
    if len(event) > 1:
        raise ValueError("several event-bound failure codes cannot hold at once")
    if event:
        return next(iter(event))
    raise ValueError(f"unknown failure codes: {sorted(c.value for c in held)}")
