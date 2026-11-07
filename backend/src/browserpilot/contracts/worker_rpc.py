"""Orchestrator <-> browser-worker RPC models (architecture 6.2, API contracts 8.1)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from browserpilot.contracts.actions import (
    Click,
    Fill,
    Navigate,
    ReadSnapshot,
    Select,
    WaitFor,
    WorkerAction,
)
from browserpilot.contracts.snapshot import SanitizedSnapshot

STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

# JSON bodies arrive as dicts of JSON types: lax mode where datetimes/UUID strings must parse.
LAX = ConfigDict(extra="forbid", frozen=True)

ErrorClass = Literal[
    "element_not_found",
    "timeout",
    "navigation_blocked",
    "network_guard",
    "payload_mismatch",
    "intervention",
    "locked",
    "dialog",
    "app_unreachable",
    "app_5xx",
    "app_unrecoverable",
    "form_rejected",
    "unknown",
]
ExecStatus = Literal["succeeded", "failed", "blocked"]
InterventionKind = Literal["mfa", "captcha", "access_denied", "session_expired", "login_failed"]
RecordKindLit = Literal["customer", "job", "invoice"]
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


# --- contexts ---------------------------------------------------------------------------------


class CreateContextRequest(BaseModel):
    model_config = STRICT
    task_id: str
    profile_id: str


class CreateContextResponse(BaseModel):
    model_config = STRICT
    context_id: str
    redactions: list[Redaction] = Field(default_factory=list)


class ContextInfo(BaseModel):
    model_config = LAX
    task_id: str
    created_at: datetime
    locked: bool


# --- snapshot / login -------------------------------------------------------------------------


class SnapshotRequest(BaseModel):
    model_config = STRICT


class Intervention(BaseModel):
    model_config = STRICT
    kind: InterventionKind


class LoginRequest(BaseModel):
    """Worker-side login with profile credential refs (resolved by SecretStore, never sent)."""

    model_config = STRICT


class LoginResponse(BaseModel):
    model_config = STRICT
    authenticated: bool
    error_class: ErrorClass | None = None
    error_message: Annotated[str, StringConstraints(max_length=300)] | None = None
    intervention: Intervention | None = None
    snapshot: SanitizedSnapshot | None = None
    redactions: list[Redaction] = Field(default_factory=list)


# --- describe_submit --------------------------------------------------------------------------


class SubmitsInfo(BaseModel):
    model_config = STRICT
    method: Literal["GET", "POST"]
    action_path: str


class SubmitField(BaseModel):
    """One field of the actual FormData. Anti-forgery fields: ``present=True``, ``value=None``."""

    model_config = STRICT
    name: str
    label: str
    type: str
    hidden: bool
    value: str | None = None
    present: Literal[True] | None = None


class SubmitTarget(BaseModel):
    model_config = STRICT
    ref: str
    role: str
    name: str
    form_id: str | None = None
    submits: SubmitsInfo


class DescribeSubmitRequest(BaseModel):
    model_config = STRICT
    ref: str


class DescribeSubmitResponse(BaseModel):
    model_config = STRICT
    form_id: str
    target: SubmitTarget
    fields: list[SubmitField]
    redactions: list[Redaction] = Field(default_factory=list)


# --- find_records -----------------------------------------------------------------------------


class FindRecordsRequest(BaseModel):
    model_config = STRICT
    kind: Literal["customer"]
    name_normalized: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    email: str | None = None


class FoundRecord(BaseModel):
    model_config = STRICT
    id: str
    name: str
    email: str | None = None


class FindRecordsResponse(BaseModel):
    model_config = STRICT
    count: Annotated[int, Field(ge=0)]
    matches: list[FoundRecord]
    redactions: list[Redaction] = Field(default_factory=list)


class FindRecordsError(BaseModel):
    model_config = STRICT
    error_class: ErrorClass
    error_message: Annotated[str, StringConstraints(max_length=300)]
    pages_visited: Annotated[int | None, Field(ge=0, le=1000)] = None
    redactions: list[Redaction] = Field(default_factory=list)


# --- execute ----------------------------------------------------------------------------------


class ExecuteRequest(BaseModel):
    """``expected_form_hash`` is present only for sensitive clicks."""

    model_config = STRICT
    step_id: str
    action: WorkerAction
    expected_form_hash: Sha256Hex | None = None


class RecordEffect(BaseModel):
    model_config = STRICT
    kind: RecordKindLit
    id: str


class PayloadMismatch(BaseModel):
    model_config = STRICT
    observed_hash: Sha256Hex


class Redaction(BaseModel):
    model_config = STRICT
    where: str
    kind: Literal["secret_pattern", "worker_secret"]
    count: Annotated[int, Field(ge=0)]


class ExecutionResult(BaseModel):
    model_config = STRICT
    status: ExecStatus
    error_class: ErrorClass | None = None
    error_message: Annotated[str, StringConstraints(max_length=300)] | None = None
    observed_url_path: str | None = None
    record_effect: RecordEffect | None = None
    intervention: Intervention | None = None
    payload_mismatch: PayloadMismatch | None = None
    redactions: list[Redaction] = Field(default_factory=list)
    snapshot: SanitizedSnapshot | None = None


__all__ = [
    "Click",
    "ContextInfo",
    "CreateContextRequest",
    "CreateContextResponse",
    "DescribeSubmitRequest",
    "DescribeSubmitResponse",
    "ExecuteRequest",
    "ExecutionResult",
    "Fill",
    "FindRecordsError",
    "FindRecordsRequest",
    "FindRecordsResponse",
    "FoundRecord",
    "Intervention",
    "LoginRequest",
    "LoginResponse",
    "Navigate",
    "PayloadMismatch",
    "ReadSnapshot",
    "RecordEffect",
    "Redaction",
    "Select",
    "SnapshotRequest",
    "SubmitField",
    "SubmitTarget",
    "SubmitsInfo",
    "WaitFor",
]
