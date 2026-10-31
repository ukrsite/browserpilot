# ruff: noqa: E501
"""SQLAlchemy 2.0 table definitions mirroring the BrowserPilot database (DB schema 2-3).

DDL is owned by the Alembic migrations (hand-written SQL, including CHECKs, guards and grants); these
models exist so repositories build statements with the expression language (no string SQL, NFR-4) and so
`alembic check` can compare shapes. Enum types are mirrored locally as string tuples; the db layer
deliberately does not import browserpilot.contracts.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SYSTEM_CHAIN_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

TASK_STATUS = (
    "PENDING",
    "RUNNING",
    "AWAITING_APPROVAL",
    "VERIFYING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
)
FAILURE_REASON = (
    "HUMAN_INTERVENTION_REQUIRED",
    "APPROVAL_REJECTED",
    "APPROVAL_EXPIRED",
    "APPROVAL_PAYLOAD_MISMATCH",
    "VERIFICATION_FAILED",
    "WORKER_INTERRUPTED",
    "STEP_LIMIT_EXCEEDED",
    "TIME_LIMIT_EXCEEDED",
    "CONSECUTIVE_FAILURES_EXCEEDED",
    "AUDIT_WRITE_FAILED",
    "MODEL_PROVIDER_ERROR",
    "AMBIGUOUS_CUSTOMER",
    "PLAN_EXHAUSTED",
    "AGENT_CANNOT_COMPLETE",
    "UNSUPPORTED_REQUEST",
    "INSUFFICIENT_TASK_DETAILS",
    "LOGIN_FAILED",
    "MOCK_APP_ERROR",
    "INFRASTRUCTURE_UNAVAILABLE",
)
USER_ROLE = ("operator", "auditor")
ACTOR_TYPE = ("user", "agent", "worker", "verifier", "system")
VALIDATION_RESULT = ("valid", "invalid")
POLICY_CLASS = ("sensitive", "non_sensitive")
STEP_STATE = (
    "proposed",
    "invalid",
    "awaiting_approval",
    "approved",
    "dispatched",
    "succeeded",
    "failed",
    "outcome_unknown",
)
APPROVAL_KIND = ("sensitive_action", "agent_requested")
APPROVAL_STATUS = ("pending", "approved", "rejected", "expired", "cancelled")
VERIFICATION_OVERALL = ("pass", "fail")
MODEL_CALL_PURPOSE = ("param_extraction", "next_action")
AUDIT_EVENT_TYPE = (
    "task.created",
    "task.duplicate_suppressed",
    "task.params_extracted",
    "task.state_changed",
    "task.cancel_requested",
    "task.flagged_for_review",
    "task.verification_overdue",
    "model.called",
    "action.proposed",
    "action.validated",
    "action.dispatched",
    "action.executed",
    "approval.requested",
    "approval.decided",
    "approval.expired",
    "approval.cancelled",
    "approval.invalid_attempt",
    "approval.payload_mismatch",
    "redaction.applied",
    "safety.violation",
    "verification.completed",
    "auth.login_succeeded",
    "auth.login_failed",
    "auth.login_throttled",
    "auth.logout",
    "access.denied",
    "audit.exported",
    "snapshot.purged",
    "system.startup_recovery",
    "system.find_customer",
    "system.profiles_synced",
)


def _enum(name: str, values: tuple[str, ...]) -> pg.ENUM:
    return pg.ENUM(*values, name=name, create_type=False)


task_status_t = _enum("task_status", TASK_STATUS)
failure_reason_t = _enum("failure_reason", FAILURE_REASON)
user_role_t = _enum("user_role", USER_ROLE)
actor_type_t = _enum("actor_type", ACTOR_TYPE)
validation_result_t = _enum("validation_result", VALIDATION_RESULT)
policy_class_t = _enum("policy_class", POLICY_CLASS)
step_state_t = _enum("step_state", STEP_STATE)
approval_kind_t = _enum("approval_kind", APPROVAL_KIND)
approval_status_t = _enum("approval_status", APPROVAL_STATUS)
verification_overall_t = _enum("verification_overall", VERIFICATION_OVERALL)
model_call_purpose_t = _enum("model_call_purpose", MODEL_CALL_PURPOSE)
audit_event_type_t = _enum("audit_event_type", AUDIT_EVENT_TYPE)

UUID = pg.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
_now = sa.text("now()")
_uuid_default = sa.text("gen_random_uuid()")


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: pg.JSONB, datetime: TS}


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    username: Mapped[str] = mapped_column(pg.CITEXT, unique=True)
    password_hash: Mapped[str] = mapped_column(sa.Text)
    role: Mapped[str] = mapped_column(user_role_t)
    disabled: Mapped[bool] = mapped_column(server_default=sa.false())
    last_login_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class LoginThrottle(Base):
    __tablename__ = "login_throttle"
    username_key: Mapped[str] = mapped_column(pg.CITEXT, primary_key=True)
    failed_count: Mapped[int] = mapped_column(server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    token_hash: Mapped[bytes] = mapped_column(pg.BYTEA, unique=True)
    csrf_hash: Mapped[bytes] = mapped_column(pg.BYTEA)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(user_role_t)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    idle_expires_at: Mapped[datetime] = mapped_column(TS)
    absolute_expires_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    ip: Mapped[str | None] = mapped_column(pg.INET)
    user_agent: Mapped[str | None] = mapped_column(sa.Text)


class BrowserProfile(Base):
    __tablename__ = "browser_profiles"
    id: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(sa.Text)
    origin: Mapped[str] = mapped_column(sa.Text)
    allowed_path_prefixes: Mapped[list[str]] = mapped_column(pg.ARRAY(sa.Text))
    login_path: Mapped[str] = mapped_column(sa.Text)
    default_currency: Mapped[str] = mapped_column(sa.CHAR(3))
    credential_ref_names: Mapped[list[str]] = mapped_column(pg.ARRAY(sa.Text))
    config: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    config_sha256: Mapped[str] = mapped_column(sa.CHAR(64))
    enabled: Mapped[bool] = mapped_column(server_default=sa.true())
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    instruction: Mapped[str] = mapped_column(sa.Text)
    target_profile: Mapped[str] = mapped_column(
        sa.Text, sa.ForeignKey("browser_profiles.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(task_status_t, server_default="PENDING")
    failure_reason: Mapped[str | None] = mapped_column(failure_reason_t)
    failure_detail: Mapped[str | None] = mapped_column(sa.Text)
    params: Mapped[dict[str, Any] | None] = mapped_column(pg.JSONB)
    params_schema_version: Mapped[str | None] = mapped_column(sa.Text)
    limits: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("users.id", ondelete="RESTRICT"))
    idempotency_key: Mapped[str | None] = mapped_column(sa.Text)
    idempotency_request_hash: Mapped[str | None] = mapped_column(sa.CHAR(64))
    needs_operator_review: Mapped[bool] = mapped_column(server_default=sa.false())
    needs_review_reason: Mapped[str | None] = mapped_column(sa.Text)
    created_records: Mapped[list[Any]] = mapped_column(
        pg.JSONB, server_default=sa.text("'[]'::jsonb")
    )
    plan_state: Mapped[dict[str, Any]] = mapped_column(
        pg.JSONB, server_default=sa.text("'{}'::jsonb")
    )
    approval_wait_seconds: Mapped[int] = mapped_column(server_default="0")
    step_count: Mapped[int] = mapped_column(server_default="0")
    consecutive_failures: Mapped[int] = mapped_column(server_default="0")
    relogin_used: Mapped[bool] = mapped_column(server_default=sa.false())
    finish_outcome: Mapped[str | None] = mapped_column(sa.Text)
    summary_display: Mapped[str | None] = mapped_column(sa.Text)
    metrics: Mapped[dict[str, Any]] = mapped_column(pg.JSONB, server_default=sa.text("'{}'::jsonb"))
    lease_owner: Mapped[str | None] = mapped_column(sa.Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(TS)
    intake_lease_owner: Mapped[str | None] = mapped_column(sa.Text)
    intake_lease_expires_at: Mapped[datetime | None] = mapped_column(TS)
    intake_attempts: Mapped[int] = mapped_column(sa.SmallInteger, server_default="0")
    intake_last_error: Mapped[str | None] = mapped_column(sa.Text)
    verifying_started_at: Mapped[datetime | None] = mapped_column(TS)
    verification_overdue_at: Mapped[datetime | None] = mapped_column(TS)
    verify_lease_owner: Mapped[str | None] = mapped_column(sa.Text)
    verify_lease_expires_at: Mapped[datetime | None] = mapped_column(TS)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT"))
    snapshot_seq: Mapped[int]
    page_path: Mapped[str] = mapped_column(sa.Text)
    content: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    content_sha256: Mapped[str] = mapped_column(sa.CHAR(64))
    element_count: Mapped[int]
    truncated: Mapped[bool] = mapped_column(server_default=sa.false())
    redaction_count: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    expires_at: Mapped[datetime] = mapped_column(
        TS, server_default=sa.text("now() + interval '30 days'")
    )

    __table_args__ = (sa.UniqueConstraint("task_id", "snapshot_seq"),)


class TaskStep(Base):
    __tablename__ = "task_steps"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT"))
    seq: Mapped[int]
    action_type: Mapped[str] = mapped_column(sa.Text)
    action_schema_version: Mapped[str] = mapped_column(sa.Text)
    proposed_action: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    validation_result: Mapped[str] = mapped_column(validation_result_t)
    validation_errors: Mapped[Any | None] = mapped_column(pg.JSONB)
    policy_class: Mapped[str | None] = mapped_column(policy_class_t)
    state: Mapped[str] = mapped_column(step_state_t, server_default="proposed")
    resolved_target: Mapped[dict[str, Any] | None] = mapped_column(pg.JSONB)
    approval_payload_hash: Mapped[str | None] = mapped_column(sa.CHAR(64))
    execution_result: Mapped[dict[str, Any] | None] = mapped_column(pg.JSONB)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID, sa.ForeignKey("snapshots.id", ondelete="SET NULL")
    )
    snapshot_sha256: Mapped[str | None] = mapped_column(sa.CHAR(64))
    rationale: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)

    __table_args__ = (
        sa.UniqueConstraint("task_id", "seq"),
        sa.UniqueConstraint("task_id", "id"),
    )


class ModelCall(Base):
    __tablename__ = "model_calls"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT"))
    step_id: Mapped[uuid.UUID | None] = mapped_column(UUID)
    outcome: Mapped[str] = mapped_column(sa.Text)
    purpose: Mapped[str] = mapped_column(model_call_purpose_t)
    provider: Mapped[str] = mapped_column(sa.Text)
    model: Mapped[str] = mapped_column(sa.Text)
    model_version: Mapped[str | None] = mapped_column(sa.Text)
    prompt_template_version: Mapped[str] = mapped_column(sa.Text)
    temperature: Mapped[float] = mapped_column(sa.Numeric(3, 2))
    attempts: Mapped[int] = mapped_column(sa.SmallInteger)
    latency_ms: Mapped[int | None]
    usage: Mapped[dict[str, Any] | None] = mapped_column(pg.JSONB)
    error_class: Mapped[str | None] = mapped_column(sa.Text)
    request_sha256: Mapped[str] = mapped_column(sa.CHAR(64))
    response_sha256: Mapped[str | None] = mapped_column(sa.CHAR(64))
    request_redacted: Mapped[Any | None] = mapped_column(pg.JSONB)
    response_redacted: Mapped[Any | None] = mapped_column(pg.JSONB)
    payloads_purged_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=_now)

    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["task_id", "step_id"],
            ["task_steps.task_id", "task_steps.id"],
            name="mc_step_fk",
            ondelete="RESTRICT",
        ),
    )


class TaskRecord(Base):
    __tablename__ = "task_records"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID)
    step_id: Mapped[uuid.UUID] = mapped_column(UUID, unique=True)
    kind: Mapped[str] = mapped_column(sa.Text)
    record_id: Mapped[str] = mapped_column(sa.Text)
    dispatched_at: Mapped[datetime] = mapped_column(TS)
    observed_at: Mapped[datetime] = mapped_column(TS, server_default=_now)

    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["task_id", "step_id"],
            ["task_steps.task_id", "task_steps.id"],
            name="task_records_step_fk",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("task_id", "kind", name="task_records_kind_once"),
        sa.UniqueConstraint("kind", "record_id", name="task_records_record_uq"),
    )


class ServiceHeartbeat(Base):
    __tablename__ = "service_heartbeats"
    service: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    instance: Mapped[str] = mapped_column(sa.Text)
    beat_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class OrchestratorStatus(Base):
    __tablename__ = "orchestrator_status"
    id: Mapped[int] = mapped_column(sa.SmallInteger, primary_key=True, server_default="1")
    instance: Mapped[str] = mapped_column(sa.Text)
    provider: Mapped[str | None] = mapped_column(sa.Text)
    model: Mapped[str | None] = mapped_column(sa.Text)
    structured_mode: Mapped[str | None] = mapped_column(sa.Text)
    key_configured: Mapped[bool] = mapped_column(server_default=sa.false())
    problems: Mapped[list[Any]] = mapped_column(pg.JSONB, server_default=sa.text("'[]'::jsonb"))
    worker_ok: Mapped[bool] = mapped_column(server_default=sa.false())
    mock_app_ok: Mapped[bool] = mapped_column(server_default=sa.false())
    beat_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT"))
    step_id: Mapped[uuid.UUID] = mapped_column(UUID, unique=True)
    kind: Mapped[str] = mapped_column(approval_kind_t)
    action_payload_hash: Mapped[str] = mapped_column(sa.CHAR(64))
    summary: Mapped[str] = mapped_column(sa.Text)
    payload: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    status: Mapped[str] = mapped_column(approval_status_t, server_default="pending")
    requested_at: Mapped[datetime] = mapped_column(TS, server_default=_now)
    expires_at: Mapped[datetime] = mapped_column(TS)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID, sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    decision_reason: Mapped[str | None] = mapped_column(sa.Text)
    consumed_at: Mapped[datetime | None] = mapped_column(TS)

    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["task_id", "step_id"],
            ["task_steps.task_id", "task_steps.id"],
            name="approvals_step_fk",
            ondelete="RESTRICT",
        ),
    )


class VerificationReport(Base):
    __tablename__ = "verification_reports"
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=_uuid_default)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT"), unique=True
    )
    scope: Mapped[str] = mapped_column(sa.Text)
    overall: Mapped[str] = mapped_column(verification_overall_t)
    safety_violation: Mapped[bool] = mapped_column(server_default=sa.false())
    checks: Mapped[list[Any]] = mapped_column(pg.JSONB)
    verifier_identity: Mapped[str] = mapped_column(sa.Text)
    started_at: Mapped[datetime] = mapped_column(TS)
    completed_at: Mapped[datetime] = mapped_column(TS, server_default=_now)


class AuditChain(Base):
    __tablename__ = "audit_chains"
    chain_id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True)
    last_seq: Mapped[int] = mapped_column(sa.BigInteger)
    last_hash: Mapped[bytes] = mapped_column(pg.BYTEA)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    chain_id: Mapped[uuid.UUID] = mapped_column(UUID)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID, sa.ForeignKey("tasks.id", ondelete="RESTRICT")
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(UUID)
    seq: Mapped[int] = mapped_column(sa.BigInteger)
    actor: Mapped[str] = mapped_column(actor_type_t)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID, sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    event_type: Mapped[str] = mapped_column(audit_event_type_t)
    payload: Mapped[dict[str, Any]] = mapped_column(pg.JSONB)
    prev_hash: Mapped[bytes] = mapped_column(pg.BYTEA)
    hash: Mapped[bytes] = mapped_column(pg.BYTEA)
    created_at: Mapped[datetime] = mapped_column(TS)

    __table_args__ = (
        sa.UniqueConstraint("chain_id", "seq", name="audit_chain_seq_uq"),
        sa.ForeignKeyConstraint(
            ["task_id", "step_id"],
            ["task_steps.task_id", "task_steps.id"],
            name="audit_step_fk",
            ondelete="RESTRICT",
        ),
    )


class AuditTypePolicy(Base):
    __tablename__ = "audit_type_policy"
    caller_role: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    event_type: Mapped[str] = mapped_column(audit_event_type_t, primary_key=True)
    actor: Mapped[str] = mapped_column(actor_type_t, primary_key=True)


# Index mirrors of the migrations' CREATE INDEX statements (DDL owns the definitions; these exist so
# `alembic check` can compare shapes). Partial predicates are passed as postgresql_where for accuracy
# of any future autogenerate render; the compare itself keys on name, columns, ordering and uniqueness.
sa.Index("sessions_user_idx", Session.user_id)
sa.Index("sessions_expiry_idx", Session.absolute_expires_at)
sa.Index(
    "tasks_idem_uq",
    Task.created_by,
    Task.idempotency_key,
    unique=True,
    postgresql_where=sa.text("idempotency_key IS NOT NULL"),
)
sa.Index("tasks_pending_fifo", Task.target_profile, Task.created_at, Task.id, postgresql_where=sa.text("status = 'PENDING'"))
sa.Index("tasks_intake", Task.created_at, Task.id, postgresql_where=sa.text("status = 'PENDING' AND params IS NULL"))
sa.Index("tasks_verifying", Task.id, postgresql_where=sa.text("status = 'VERIFYING'"))
sa.Index("tasks_list", Task.created_at.desc(), Task.id.desc())
sa.Index("tasks_status_list", Task.status, Task.created_at.desc())
sa.Index(
    "tasks_partial_flag",
    Task.created_at.desc(),
    postgresql_where=sa.text("jsonb_array_length(created_records) > 0 AND status <> 'SUCCEEDED'"),
)
sa.Index("tasks_review_flag", Task.created_at.desc(), postgresql_where=sa.text("needs_operator_review"))
sa.Index(
    "tasks_one_active_per_profile",
    Task.target_profile,
    unique=True,
    postgresql_where=sa.text("status IN ('RUNNING','AWAITING_APPROVAL','VERIFYING')"),
)
sa.Index("snapshots_expires_idx", Snapshot.expires_at)
sa.Index("task_steps_task_idx", TaskStep.task_id, TaskStep.seq)
sa.Index(
    "task_steps_open_idx",
    TaskStep.task_id,
    postgresql_where=sa.text("state IN ('awaiting_approval','approved','dispatched')"),
)
sa.Index("model_calls_step_uq", ModelCall.step_id, unique=True, postgresql_where=sa.text("step_id IS NOT NULL"))
sa.Index("model_calls_task_idx", ModelCall.task_id, ModelCall.created_at)
sa.Index("model_calls_purge_idx", ModelCall.created_at, postgresql_where=sa.text("payloads_purged_at IS NULL"))
sa.Index(
    "approvals_one_pending_per_task",
    Approval.task_id,
    unique=True,
    postgresql_where=sa.text("status = 'pending'"),
)
sa.Index("approvals_queue_idx", Approval.status, Approval.requested_at.desc())
sa.Index("approvals_task_idx", Approval.task_id, Approval.requested_at)
sa.Index("approvals_expiry_idx", Approval.expires_at, postgresql_where=sa.text("status = 'pending'"))
sa.Index("audit_task_seq_idx", AuditEvent.task_id, AuditEvent.seq, postgresql_where=sa.text("task_id IS NOT NULL"))
sa.Index("audit_type_time_idx", AuditEvent.event_type, AuditEvent.created_at)
sa.Index("audit_actor_time_idx", AuditEvent.actor, AuditEvent.created_at)
sa.Index("audit_time_idx", AuditEvent.created_at, AuditEvent.id)
sa.Index("audit_step_idx", AuditEvent.step_id, postgresql_where=sa.text("step_id IS NOT NULL"))
