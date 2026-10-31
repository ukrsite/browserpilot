"""TC-P.28: classification order for model responses (PRD FR-58, FR-66; architecture 9.1)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from browserpilot.contracts.reasons import FailureReason as R
from browserpilot.domain.validation import (
    classify_next_action_response,
    classify_param_extraction_response,
)

pytestmark = pytest.mark.unit

ACTION = {"action": {"type": "read_snapshot"}}
STOPS = ["tool_use", "end_turn", "length", "other"]


def na(**kw: Any) -> Any:
    base: dict[str, Any] = {"provider_error": False, "refusal": False, "parsed": None, "stop_reason": "end_turn"}
    base.update(kw)
    return classify_next_action_response(**base)


@pytest.mark.tc("TC-P.28")
@pytest.mark.parametrize(
    ("kwargs", "kind", "code", "creates_step", "counts"),
    [
        # (1) provider error after retries: MODEL_PROVIDER_ERROR, no step
        ({"provider_error": True, "stop_reason": None}, "provider_error", R.MODEL_PROVIDER_ERROR, False, False),
        # (2) a structured action is present: one step (valid or invalid decided later)
        ({"parsed": ACTION, "stop_reason": "tool_use"}, "step", None, True, False),
        ({"parsed": {"action": [1, 2]}, "stop_reason": "tool_use"}, "step", None, True, False),  # multiple actions
        ({"parsed": {"bogus": 1}, "stop_reason": "tool_use"}, "step", None, True, False),  # malformed arguments
        ({"parsed": ACTION, "stop_reason": "end_turn"}, "step", None, True, False),
        # (3) end_turn with no structured action: PLAN_EXHAUSTED, no step, not counted
        ({"parsed": None, "stop_reason": "end_turn"}, "plan_exhausted", R.PLAN_EXHAUSTED, False, False),
        # (4) length / other / refusal with no structured action: unparseable invalid step that counts
        ({"parsed": None, "stop_reason": "length"}, "unparseable", None, True, True),
        ({"parsed": None, "stop_reason": "other"}, "unparseable", None, True, True),
        ({"parsed": None, "stop_reason": None, "refusal": True}, "unparseable", None, True, True),
        ({"parsed": None, "stop_reason": "end_turn", "refusal": True}, "unparseable", None, True, True),
        ({"parsed": None, "stop_reason": "tool_use"}, "unparseable", None, True, True),  # tool_use but no parseable input
    ],
)
def test_next_action_order_table(kwargs: dict[str, Any], kind: str, code: R | None, creates_step: bool, counts: bool) -> None:
    out = na(**kwargs)
    assert out.kind == kind
    assert out.failure_code is code
    assert out.creates_step is creates_step
    assert out.counts_toward_limits is counts


@pytest.mark.tc("TC-P.28")
def test_provider_error_outranks_everything_else() -> None:
    for refusal, parsed, stop in itertools.product([False, True], [None, ACTION], STOPS):
        assert na(provider_error=True, refusal=refusal, parsed=parsed, stop_reason=stop).kind == "provider_error"


@pytest.mark.tc("TC-P.28")
def test_structured_action_outranks_end_turn_and_unparseable() -> None:
    for stop in STOPS:
        assert na(parsed=ACTION, stop_reason=stop).kind == "step"


@pytest.mark.tc("TC-P.28")
def test_classification_is_total_and_deterministic() -> None:
    seen = set()
    for pe, ref, parsed, stop in itertools.product([False, True], [False, True], [None, ACTION], [*STOPS, None]):
        a = na(provider_error=pe, refusal=ref, parsed=parsed, stop_reason=stop)
        b = na(provider_error=pe, refusal=ref, parsed=parsed, stop_reason=stop)
        assert a == b
        seen.add(a.kind)
    assert seen == {"provider_error", "step", "plan_exhausted", "unparseable"}


def pe(**kw: Any) -> Any:
    base: dict[str, Any] = {"provider_error": False, "refusal": False, "parsed": None, "schema_valid": False, "attempts_used": 1}
    base.update(kw)
    return classify_param_extraction_response(**base)


@pytest.mark.tc("TC-P.28")
@pytest.mark.parametrize(
    ("kwargs", "action", "code"),
    [
        ({"provider_error": True}, "fail", R.MODEL_PROVIDER_ERROR),  # final at once, no further intake attempt
        ({"provider_error": True, "attempts_used": 1}, "fail", R.MODEL_PROVIDER_ERROR),
        ({"refusal": True}, "fail", R.UNSUPPORTED_REQUEST),  # immediately
        ({"parsed": {"requested_scope": "customer"}, "schema_valid": True}, "accept", None),
        ({"parsed": None, "attempts_used": 1}, "retry", None),  # empty extraction
        ({"parsed": {"x": 1}, "schema_valid": False, "attempts_used": 2}, "retry", None),
        ({"parsed": None, "attempts_used": 3}, "fail", R.INSUFFICIENT_TASK_DETAILS),
        ({"parsed": {"x": 1}, "schema_valid": False, "attempts_used": 3}, "fail", R.INSUFFICIENT_TASK_DETAILS),
    ],
)
def test_param_extraction_table(kwargs: dict[str, Any], action: str, code: R | None) -> None:
    out = pe(**kwargs)
    assert out.action == action
    assert out.failure_code is code
