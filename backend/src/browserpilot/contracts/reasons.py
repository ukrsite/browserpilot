"""Failure reasons (FR-48), task states (FR-2) and the audit event types used by the tracer."""

from __future__ import annotations

from enum import StrEnum


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    VERIFYING = "VERIFYING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class FailureReason(StrEnum):
    """Closed FR-48 catalogue: exactly 19 codes."""

    HUMAN_INTERVENTION_REQUIRED = "HUMAN_INTERVENTION_REQUIRED"
    APPROVAL_REJECTED = "APPROVAL_REJECTED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    APPROVAL_PAYLOAD_MISMATCH = "APPROVAL_PAYLOAD_MISMATCH"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    WORKER_INTERRUPTED = "WORKER_INTERRUPTED"
    STEP_LIMIT_EXCEEDED = "STEP_LIMIT_EXCEEDED"
    TIME_LIMIT_EXCEEDED = "TIME_LIMIT_EXCEEDED"
    CONSECUTIVE_FAILURES_EXCEEDED = "CONSECUTIVE_FAILURES_EXCEEDED"
    AUDIT_WRITE_FAILED = "AUDIT_WRITE_FAILED"
    MODEL_PROVIDER_ERROR = "MODEL_PROVIDER_ERROR"
    AMBIGUOUS_CUSTOMER = "AMBIGUOUS_CUSTOMER"
    PLAN_EXHAUSTED = "PLAN_EXHAUSTED"
    AGENT_CANNOT_COMPLETE = "AGENT_CANNOT_COMPLETE"
    UNSUPPORTED_REQUEST = "UNSUPPORTED_REQUEST"
    INSUFFICIENT_TASK_DETAILS = "INSUFFICIENT_TASK_DETAILS"
    LOGIN_FAILED = "LOGIN_FAILED"
    MOCK_APP_ERROR = "MOCK_APP_ERROR"
    INFRASTRUCTURE_UNAVAILABLE = "INFRASTRUCTURE_UNAVAILABLE"


# FR-58: single deterministic precedence order (first match wins) for ranked conditions.
FAILURE_PRECEDENCE: tuple[FailureReason, ...] = (
    FailureReason.WORKER_INTERRUPTED,
    FailureReason.AUDIT_WRITE_FAILED,
    FailureReason.HUMAN_INTERVENTION_REQUIRED,
    FailureReason.LOGIN_FAILED,
    FailureReason.APPROVAL_PAYLOAD_MISMATCH,
    FailureReason.MODEL_PROVIDER_ERROR,
    FailureReason.AMBIGUOUS_CUSTOMER,
    FailureReason.INFRASTRUCTURE_UNAVAILABLE,
    FailureReason.TIME_LIMIT_EXCEEDED,
    FailureReason.STEP_LIMIT_EXCEEDED,
    FailureReason.MOCK_APP_ERROR,
    FailureReason.CONSECUTIVE_FAILURES_EXCEEDED,
    FailureReason.PLAN_EXHAUSTED,
)


def pick_failure_reason(candidates: set[FailureReason]) -> FailureReason:
    """FR-58: ranked codes by precedence; event-bound codes only when no ranked code holds."""
    for code in FAILURE_PRECEDENCE:
        if code in candidates:
            return code
    if not candidates:
        raise ValueError("no failure candidates")
    return sorted(candidates, key=lambda c: c.value)[0]


class AuditEventType(StrEnum):
    """The closed DB ``audit_event_type`` catalogue (31 values, 0001); parity pinned by TC-D.22."""

    TASK_CREATED = "task.created"
    TASK_DUPLICATE_SUPPRESSED = "task.duplicate_suppressed"
    TASK_PARAMS_EXTRACTED = "task.params_extracted"
    TASK_STATE_CHANGED = "task.state_changed"
    TASK_CANCEL_REQUESTED = "task.cancel_requested"
    TASK_FLAGGED_FOR_REVIEW = "task.flagged_for_review"
    TASK_VERIFICATION_OVERDUE = "task.verification_overdue"
    MODEL_CALLED = "model.called"
    ACTION_PROPOSED = "action.proposed"
    ACTION_VALIDATED = "action.validated"
    ACTION_DISPATCHED = "action.dispatched"
    ACTION_EXECUTED = "action.executed"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    APPROVAL_EXPIRED = "approval.expired"
    APPROVAL_CANCELLED = "approval.cancelled"
    APPROVAL_INVALID_ATTEMPT = "approval.invalid_attempt"
    APPROVAL_PAYLOAD_MISMATCH = "approval.payload_mismatch"
    REDACTION_APPLIED = "redaction.applied"
    SAFETY_VIOLATION = "safety.violation"
    VERIFICATION_COMPLETED = "verification.completed"
    AUTH_LOGIN_SUCCEEDED = "auth.login_succeeded"
    AUTH_LOGIN_FAILED = "auth.login_failed"
    AUTH_LOGIN_THROTTLED = "auth.login_throttled"
    AUTH_LOGOUT = "auth.logout"
    ACCESS_DENIED = "access.denied"
    AUDIT_EXPORTED = "audit.exported"
    SNAPSHOT_PURGED = "snapshot.purged"
    SYSTEM_STARTUP_RECOVERY = "system.startup_recovery"
    SYSTEM_FIND_CUSTOMER = "system.find_customer"
    SYSTEM_PROFILES_SYNCED = "system.profiles_synced"
