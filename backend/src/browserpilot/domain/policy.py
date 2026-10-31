"""Sensitivity and scope policy (architecture 7.3, FR-28, FR-64). Deterministic and total."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from browserpilot.contracts.actions import ActionModel, Click
from browserpilot.contracts.params import TaskParams
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.snapshot import Button, SanitizedSnapshot
from browserpilot.domain.allowlist import normalize_path

PolicyClass = Literal["sensitive", "non_sensitive", "reject"]


class FindCustomerResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    count: int
    customer_id: str | None = None


class PlanState(BaseModel):
    """Code-derived plan state (5.4); only the part the policy needs."""

    model_config = ConfigDict(frozen=True)
    find_customer: FindCustomerResult | None = None


class TaskRecordRef(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["customer", "job", "invoice"]
    id: str


@dataclass(frozen=True)
class PolicyVerdict:
    klass: PolicyClass
    reason: str | None = None  # names the rule only, never lookup internals
    record_kind: Literal["customer", "job", "invoice"] | None = None


def classify(
    action: ActionModel,
    snapshot: SanitizedSnapshot | None,
    profile: BrowserProfile,
    params: TaskParams | None,
    plan_state: PlanState,
    task_records: Sequence[TaskRecordRef],
) -> PolicyVerdict:
    if not isinstance(action, Click):
        return PolicyVerdict("non_sensitive")
    node = snapshot.ref_table().get(action.target) if snapshot is not None else None
    if node is None:
        return PolicyVerdict("sensitive", "unresolved click target (fail closed)")
    if not isinstance(node, Button) or node.submits is None:
        return PolicyVerdict("non_sensitive")

    submits = node.submits
    # The action path is page-supplied: compare it only in normalised form (percent-decoded,
    # dot-segments resolved). A path that cannot be normalised is unsafe and fails closed.
    action_path = normalize_path(submits.action_path)
    if action_path is None:
        return PolicyVerdict("reject", "unsafe form action")
    if len(action_path) > 1:
        # one spelling per path, trailing slash ignored
        action_path = action_path.rstrip("/") or "/"
    kind = profile.record_forms.get(action_path)
    if kind is not None:
        if params is None or not params.scope.permits(kind):
            return PolicyVerdict("reject", f"creating a {kind} is outside the task scope", kind)
        if any(r.kind == kind for r in task_records):
            return PolicyVerdict("reject", f"a {kind} was already created by this task", kind)
        if kind == "customer":
            fc = plan_state.find_customer
            if fc is None or fc.count != 0:
                return PolicyVerdict(
                    "reject", "customer creation requires a lookup with zero matches", kind
                )
        return PolicyVerdict("sensitive", None, kind)

    if submits.method != "GET" and action_path not in profile.nonsensitive_form_actions:
        return PolicyVerdict("sensitive", "non-search form submit (default-sensitive)")
    return PolicyVerdict("non_sensitive")
