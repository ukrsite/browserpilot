# ruff: noqa: E501
"""TC-8.1 (D-11 arrival, plan S7a line 460): one valid example of each of the 8 typed actions through the
validation pipeline and the policy classifier.

The substance is asserted identically to the S3 unit suites (``tests/unit/test_validation.py`` family,
``tests/unit/test_policy.py``) which carry no S7a tag; this module is the single tagged owner. ``finish`` and
``request_approval`` are asserted to be ``non_sensitive`` in policy — i.e. they never reach the record-creating
worker dispatch the sensitive path goes through (the execution side of every action type is covered by the
SUCCEEDED runs in this directory).
"""

from __future__ import annotations

import pytest
from browserpilot.contracts.params import (
    CustomerParams,
    InvoiceParams,
    JobParams,
    TaskParams,
    TaskScope,
)
from browserpilot.domain.policy import FindCustomerResult, PlanState, classify
from browserpilot.domain.validation import validate_action

from tests.unit._factories import ORIGIN, ctx, profile, snapshot

pytestmark = [pytest.mark.unit, pytest.mark.tc("TC-8.1")]

_PARAMS = TaskParams(
    scope=TaskScope.INVOICE,
    customer=CustomerParams(name="Beta Heating", name_normalized="beta heating"),
    job=JobParams(description="boiler repair"),
    invoice=InvoiceParams(amount="450.00", currency="USD"),
)
_PLAN = PlanState(find_customer=FindCustomerResult(count=0))

# (action-type, model-output envelope, expected policy class)
VALID_EXAMPLES: list[tuple[str, dict[str, object], str]] = [
    ("navigate", {"action": {"type": "navigate", "url": f"{ORIGIN}/app/customers"}}, "non_sensitive"),
    ("click", {"action": {"type": "click", "target": "s7e10"}}, "non_sensitive"),
    ("fill", {"action": {"type": "fill", "target": "s7e3", "text": "Beta Heating"}}, "non_sensitive"),
    ("select", {"action": {"type": "select", "target": "s7e4", "option": "a"}}, "non_sensitive"),
    (
        "wait_for",
        {"action": {"type": "wait_for", "condition": {"kind": "text_visible", "text": "New customer"}, "timeout_ms": 1000}},
        "non_sensitive",
    ),
    ("read_snapshot", {"action": {"type": "read_snapshot"}}, "non_sensitive"),
    (
        "request_approval",
        {"action": {"type": "request_approval", "summary": "Approve the pending customer draft."}},
        "non_sensitive",  # never reaches the worker as an executable browser action
    ),
    (
        "finish",
        {"action": {"type": "finish", "outcome": "completed", "summary": "Created the records."}},
        "non_sensitive",
    ),
    # the sensitive class of the family: a record-creating submit click (approval-gated dispatch, no auto-execute)
    ("click.sensitive", {"action": {"type": "click", "target": "s7e5"}}, "sensitive"),
]


@pytest.mark.parametrize(("name", "envelope", "klass"), VALID_EXAMPLES, ids=[e[0] for e in VALID_EXAMPLES])
def test_valid_example_of_each_action_type(name: str, envelope: dict[str, object], klass: str) -> None:
    res = validate_action(envelope, ctx())
    assert res.result == "valid", (name, res.errors)
    verdict = classify(res.action, snapshot(), profile(), _PARAMS, _PLAN, [])
    assert verdict.klass == klass, (name, verdict)


def test_finish_and_request_approval_are_never_worker_bound() -> None:
    """The two control actions classify non-sensitive and carry no target/url — there is nothing to dispatch."""
    for env in (VALID_EXAMPLES[6][1], VALID_EXAMPLES[7][1]):
        res = validate_action(env, ctx())
        assert res.result == "valid"
        data = res.action.model_dump(mode="json", exclude_none=True)
        assert "target" not in data and "url" not in data, data
        assert classify(res.action, snapshot(), profile(), _PARAMS, _PLAN, []).klass == "non_sensitive"
