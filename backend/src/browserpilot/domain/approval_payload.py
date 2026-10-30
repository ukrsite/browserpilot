"""ApprovalPayload, RFC 8785 canonical JSON and SHA-256 (architecture 7.4)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from browserpilot.contracts.actions import ActionModel

PAYLOAD_VERSION = 1
Kind = Literal["customer", "job", "invoice", "unknown"]


class PayloadField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    label: str
    type: str
    hidden: bool
    value: str | None  # string, "[secret:<ref_name>]", or None for an anti-forgery field
    present: Literal[True] | None = None  # True only for profile-declared anti-forgery fields


class PayloadSubmits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    method: Literal["GET", "POST"]
    action_path: str


class PayloadTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ref: str
    role: str
    name: str
    form_id: str | None = None  # shown, never hashed (per-snapshot)
    submits: PayloadSubmits


class PayloadProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    currency_default: str


class ApprovalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)
    v: int = PAYLOAD_VERSION
    task_id: str
    step_id: str
    approval_kind: Literal["sensitive_action", "agent_requested"]
    action: ActionModel
    target: PayloadTarget | None = None  # absent for agent_requested
    page_path: str | None = None
    fields: Sequence[PayloadField] = ()
    record_kind: Kind = "unknown"
    profile: PayloadProfile


def hashed_dict(payload: ApprovalPayload) -> dict[str, Any]:
    """The structure that is canonicalised and hashed (``form_id``, ``rationale`` excluded)."""
    action = payload.action.model_dump(mode="json", exclude={"rationale"}, exclude_none=True)
    out: dict[str, Any] = {
        "v": payload.v,
        "task_id": payload.task_id,
        "step_id": payload.step_id,
        "approval_kind": payload.approval_kind,
        "action": action,
        "page": {"path": payload.page_path},
        "fields": [_field_dict(f) for f in payload.fields],
        "record_kind": payload.record_kind,
        "profile": {"id": payload.profile.id, "currency_default": payload.profile.currency_default},
    }
    if payload.target is not None:
        t = payload.target
        out["target"] = {
            "ref": t.ref,
            "role": t.role,
            "name": t.name,
            "submits": {"method": t.submits.method, "action_path": t.submits.action_path},
        }
    return out


def _field_dict(f: PayloadField) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": f.name,
        "label": f.label,
        "type": f.type,
        "hidden": f.hidden,
        "value": f.value,
    }
    if f.present:
        d["present"] = True
    return d


def _jcs(value: Any, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(json.dumps(value, ensure_ascii=False))
    elif isinstance(value, int):
        out.append(str(value))
    elif isinstance(value, list | tuple):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            _jcs(item, out)
        out.append("]")
    elif isinstance(value, dict):
        out.append("{")
        # RFC 8785 sorts member names by UTF-16 code units.
        for i, key in enumerate(sorted(value, key=lambda k: str(k).encode("utf-16-be"))):
            if i:
                out.append(",")
            out.append(json.dumps(str(key), ensure_ascii=False))
            out.append(":")
            _jcs(value[key], out)
        out.append("}")
    else:
        raise TypeError(f"not canonicalisable: {type(value).__name__}")  # floats are never hashed


def canonical_json(obj: Any) -> bytes:
    """RFC 8785 (JCS) canonical JSON, UTF-8.

    Stdlib implementation, because C1 forbids ``rfc8785`` inside ``domain``. It covers the types
    the payload uses (null, bool, int, str, list, dict) and rejects floats. A unit test
    cross-checks it against the ``rfc8785`` package.
    """
    parts: list[str] = []
    _jcs(obj, parts)
    return "".join(parts).encode("utf-8")


def payload_hash(payload: ApprovalPayload) -> str:
    """Lowercase hex SHA-256 of the JCS form of the hashed payload."""
    return hashlib.sha256(canonical_json(hashed_dict(payload))).hexdigest()


def display_dict(payload: ApprovalPayload) -> dict[str, Any]:
    """The payload shown to the operator: the hashed structure plus the per-snapshot ``form_id``."""
    d = hashed_dict(payload)
    if payload.target is not None and payload.target.form_id is not None:
        d["target"]["form_id"] = payload.target.form_id
    return d
