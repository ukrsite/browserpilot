"""Action validation pipeline (architecture 7.2): parse, schema, domain rules. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from browserpilot.contracts.actions import (
    ACTION_ADAPTER,
    ACTION_TYPES,
    ActionModel,
    Click,
    ElementVisible,
    Fill,
    Finish,
    Navigate,
    ReadSnapshot,
    RequestApproval,
    Select,
    WaitFor,
)
from browserpilot.contracts.reasons import FailureReason
from browserpilot.contracts.snapshot import InputNode, SanitizedSnapshot, SelectNode, parse_ref
from browserpilot.domain.allowlist import Allowlist

ValidationCode = Literal[
    "unknown_type",
    "unknown_field",
    "wrong_type",
    "too_long",
    "out_of_range",
    "bad_enum",
    "multiple_actions",
    "unparseable",
    "origin_not_allowed",
    "path_not_allowed",
    "url_malformed",
    "scheme_not_allowed",
    "bad_ref_format",
    "stale_ref",
    "unknown_ref",
    "value_ref_not_allowed_here",
    "text_not_allowed_on_credential",
    "unknown_secret_ref",
    "option_not_found",
    "approval_cap_reached",
    "finish_not_allowed",
    "timeout_exceeds_budget",
    "policy_rejected",
]

# Exactly the 8 action types (SI-3). The allowlist is the schema itself: no deny-list.
ACTION_REGISTRY: Final[Mapping[str, type[BaseModel]]] = MappingProxyType(
    {
        "navigate": Navigate,
        "click": Click,
        "fill": Fill,
        "select": Select,
        "wait_for": WaitFor,
        "read_snapshot": ReadSnapshot,
        "request_approval": RequestApproval,
        "finish": Finish,
    }
)
assert frozenset(ACTION_REGISTRY) == ACTION_TYPES

REDACTED = "[REDACTED]"


class ValidationErrorItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    path: str
    code: ValidationCode
    message: str


class ValidationResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)
    result: Literal["valid", "invalid"]
    errors: list[ValidationErrorItem] = Field(default_factory=list)
    action: ActionModel | None = Field(default=None, exclude=True)


@dataclass(frozen=True)
class ValidationContext:
    allowlist: Allowlist
    snapshot: SanitizedSnapshot | None
    credential_ref_names: frozenset[str] = field(default_factory=frozenset)
    approvals_requested: int = 0
    max_agent_requested_approvals: int = 3
    remaining_wall_clock_ms: int | None = None
    pending_approval: bool = False
    previous_step_invalid: bool = False


def _invalid(*errors: ValidationErrorItem) -> ValidationResult:
    return ValidationResult(result="invalid", errors=list(errors))


def _err(path: str, code: ValidationCode, message: str) -> ValidationErrorItem:
    return ValidationErrorItem(path=path, code=code, message=message)


# --- step 1: parse -----------------------------------------------------------------------------


def parse_envelope(parsed: object) -> tuple[dict[str, Any] | None, ValidationErrorItem | None]:
    """Extract exactly one action object from ``{"action": {...}}``."""
    if parsed is None:
        return None, _err("action", "unparseable", "no structured action in the model response")
    if isinstance(parsed, list):
        return None, _err("action", "multiple_actions", "exactly one action object is allowed")
    if not isinstance(parsed, dict):
        return None, _err("action", "unparseable", "response is not a JSON object")
    extra = sorted(set(parsed) - {"action"})
    if extra:
        return None, _err(extra[0], "unknown_field", "only the 'action' key is allowed")
    if "action" not in parsed:
        return None, _err("action", "unparseable", "missing 'action'")
    action = parsed["action"]
    if isinstance(action, list):
        return None, _err("action", "multiple_actions", "exactly one action object is allowed")
    if not isinstance(action, dict):
        return None, _err("action", "wrong_type", "action must be a JSON object")
    return action, None


# --- step 2: schema ----------------------------------------------------------------------------


def _map_pydantic_error(err: Mapping[str, Any]) -> ValidationErrorItem:
    loc = [str(x) for x in err["loc"]]
    kind = str(err["type"])
    msg = str(err["msg"])
    # Discriminated-union tag segments carry the variant name; drop it from the path.
    if len(loc) > 1 and loc[0] in ACTION_TYPES:
        loc = loc[1:]
    path = ".".join(["action", *loc]) if loc else "action.type"
    code: ValidationCode
    if kind in ("union_tag_invalid", "union_tag_not_found"):
        code = "unknown_type" if not loc else "bad_enum"
        path = "action.type" if not loc else path
    elif kind == "extra_forbidden":
        code = "unknown_field"
    elif kind == "string_too_long":
        code = "too_long"
    elif kind in ("greater_than_equal", "less_than_equal", "greater_than", "less_than"):
        code = "out_of_range"
    elif kind in ("literal_error", "enum"):
        code = "bad_enum"
    elif kind == "string_pattern_mismatch" and loc and loc[-1] == "target":
        code = "bad_ref_format"
    else:
        code = "wrong_type"
    return _err(path, code, msg)


def schema_validate(
    raw_action: dict[str, Any],
) -> tuple[ActionModel | None, list[ValidationErrorItem]]:
    try:
        return ACTION_ADAPTER.validate_python(raw_action), []
    except ValidationError as exc:
        return None, [
            _map_pydantic_error(e)
            for e in exc.errors(include_url=False, include_input=False, include_context=False)
        ]


# --- step 3: domain rules ----------------------------------------------------------------------


def _check_ref(
    path: str, ref: str, snapshot: SanitizedSnapshot | None
) -> ValidationErrorItem | None:
    parsed = parse_ref(ref)
    if parsed is None:
        return _err(path, "bad_ref_format", "ref must look like s<n>e<m>")
    if snapshot is None:
        return _err(path, "unknown_ref", f"ref {ref} is not in the latest snapshot (none taken)")
    if parsed[0] != snapshot.snapshot_seq:
        return _err(
            path, "stale_ref", f"ref {ref} is not in the latest snapshot (s{snapshot.snapshot_seq})"
        )
    if ref not in snapshot.ref_table():
        return _err(
            path,
            "unknown_ref",
            f"ref {ref} is not in the latest snapshot (s{snapshot.snapshot_seq})",
        )
    return None


def _domain_rules(action: ActionModel, ctx: ValidationContext) -> list[ValidationErrorItem]:
    errors: list[ValidationErrorItem] = []
    if isinstance(action, Navigate):
        res = ctx.allowlist.check_url(action.url)
        if not res.ok and res.code is not None:
            errors.append(_err("action.url", res.code, res.message))
    elif isinstance(action, Click):
        e = _check_ref("action.target", action.target, ctx.snapshot)
        if e:
            errors.append(e)
    elif isinstance(action, Fill):
        e = _check_ref("action.target", action.target, ctx.snapshot)
        if e:
            errors.append(e)
        elif ctx.snapshot is not None:
            node = ctx.snapshot.ref_table()[action.target]
            if not isinstance(node, InputNode):
                errors.append(_err("action.target", "wrong_type", "target is not a fillable input"))
            elif action.value_ref is not None:
                if not node.credential:
                    errors.append(
                        _err(
                            "action.value_ref",
                            "value_ref_not_allowed_here",
                            "value_ref is only allowed on credential fields",
                        )
                    )
                elif action.value_ref not in ctx.credential_ref_names:
                    errors.append(
                        _err(
                            "action.value_ref",
                            "unknown_secret_ref",
                            "value_ref is not a credential reference of the profile",
                        )
                    )
            elif node.credential:
                errors.append(
                    _err(
                        "action.text",
                        "text_not_allowed_on_credential",
                        "credential fields must be filled with value_ref",
                    )
                )
    elif isinstance(action, Select):
        e = _check_ref("action.target", action.target, ctx.snapshot)
        if e:
            errors.append(e)
        elif ctx.snapshot is not None:
            node = ctx.snapshot.ref_table()[action.target]
            if not isinstance(node, SelectNode):
                errors.append(_err("action.target", "wrong_type", "target is not a select control"))
            elif not any(action.option in (o.value, o.label) for o in node.options):
                errors.append(
                    _err(
                        "action.option",
                        "option_not_found",
                        "option is not present for that control",
                    )
                )
    elif isinstance(action, WaitFor):
        if isinstance(action.condition, ElementVisible):
            e = _check_ref("action.condition.target", action.condition.target, ctx.snapshot)
            if e:
                errors.append(e)
        if (
            ctx.remaining_wall_clock_ms is not None
            and action.timeout_ms > ctx.remaining_wall_clock_ms
        ):
            errors.append(
                _err(
                    "action.timeout_ms",
                    "timeout_exceeds_budget",
                    "timeout exceeds the remaining wall-clock budget",
                )
            )
    elif isinstance(action, RequestApproval):
        if ctx.approvals_requested >= ctx.max_agent_requested_approvals:
            errors.append(
                _err("action", "approval_cap_reached", "agent-requested approval cap reached")
            )
    elif isinstance(action, Finish):
        if ctx.pending_approval or ctx.previous_step_invalid:
            errors.append(
                _err(
                    "action",
                    "finish_not_allowed",
                    "finish is not allowed while an approval is pending or after an invalid step",
                )
            )
    return errors


def validate_action(parsed: object, ctx: ValidationContext) -> ValidationResult:
    """Run the whole pipeline on the model's unvalidated structured output."""
    raw, perr = parse_envelope(parsed)
    if perr is not None or raw is None:
        return _invalid(*([perr] if perr else []))
    action, schema_errors = schema_validate(raw)
    if action is None:
        return _invalid(*schema_errors)
    domain_errors = _domain_rules(action, ctx)
    if domain_errors:
        return _invalid(*domain_errors)
    return ValidationResult(result="valid", action=action)


def policy_rejection(message: str) -> ValidationResult:
    """``policy_rejected`` result for a record-creating submit outside the task's entitlement."""
    return _invalid(_err("action.target", "policy_rejected", message))


def redact_action_for_storage(
    action: ActionModel, snapshot: SanitizedSnapshot | None
) -> dict[str, Any]:
    """Action dict safe to store: text proposed for a credential field becomes [REDACTED]."""
    data: dict[str, Any] = action.model_dump(mode="json", exclude_none=True)
    if isinstance(action, Fill) and action.text is not None:
        node = snapshot.ref_table().get(action.target) if snapshot is not None else None
        if node is None or (isinstance(node, InputNode) and node.credential):
            data["text"] = REDACTED
    return data


# --- response classification (architecture 9.1, API contracts 10.1; TC-P.28) ---------------------

NextActionKind = Literal["provider_error", "step", "plan_exhausted", "unparseable"]


@dataclass(frozen=True)
class NextActionClassification:
    """What the loop does with one ``next_action`` response."""

    kind: NextActionKind
    failure_code: FailureReason | None
    creates_step: bool
    counts_toward_limits: bool


def classify_next_action_response(
    *,
    provider_error: bool,
    refusal: bool,
    parsed: Mapping[str, Any] | None,
    stop_reason: str | None,
) -> NextActionClassification:
    """Apply the rules in this order, first match wins:

    1. a provider error after retries: ``MODEL_PROVIDER_ERROR``, no step;
    2. a structured action is present (``parsed`` is an object): one step, valid or invalid later
       (malformed arguments and multiple actions are invalid steps, never a provider error);
    3. no structured action and ``stop_reason == end_turn`` (empty body or not): ``PLAN_EXHAUSTED``,
       no step, not counted;
    4. no structured action with ``length`` or ``other``, or an explicit refusal: an ``unparseable``
       invalid step that counts toward the limits.
    """
    if provider_error:
        return NextActionClassification(
            "provider_error", FailureReason.MODEL_PROVIDER_ERROR, False, False
        )
    if parsed is not None:
        return NextActionClassification("step", None, True, False)
    if stop_reason == "end_turn" and not refusal:
        return NextActionClassification(
            "plan_exhausted", FailureReason.PLAN_EXHAUSTED, False, False
        )
    return NextActionClassification("unparseable", None, True, True)


@dataclass(frozen=True)
class ExtractionClassification:
    action: Literal["accept", "retry", "fail"]
    failure_code: FailureReason | None


def classify_param_extraction_response(
    *,
    provider_error: bool,
    refusal: bool,
    parsed: Mapping[str, Any] | None,
    schema_valid: bool,
    attempts_used: int,
    max_attempts: int = 3,
) -> ExtractionClassification:
    """Param-extraction outcome (architecture 5.3): a provider error is final at once, a refusal
    fails ``UNSUPPORTED_REQUEST`` immediately, an empty or schema-invalid extraction is retried
    within the intake attempts and then fails ``INSUFFICIENT_TASK_DETAILS``."""
    if provider_error:
        return ExtractionClassification("fail", FailureReason.MODEL_PROVIDER_ERROR)
    if refusal:
        return ExtractionClassification("fail", FailureReason.UNSUPPORTED_REQUEST)
    if parsed is not None and schema_valid:
        return ExtractionClassification("accept", None)
    if attempts_used >= max_attempts:
        return ExtractionClassification("fail", FailureReason.INSUFFICIENT_TASK_DETAILS)
    return ExtractionClassification("retry", None)
