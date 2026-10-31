"""ApprovalPayload, RFC 8785 canonical JSON and SHA-256 (architecture 7.4)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import HTTP as _EMAIL_HTTP_POLICY  # noqa: N811
from typing import Any, Literal
from urllib.parse import parse_qsl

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


_MAX_SAFE_INT = 2**53 - 1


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
        if abs(value) > _MAX_SAFE_INT:  # outside the IEEE-754 safe domain RFC 8785 numbers live in
            raise TypeError("integer outside the RFC 8785 safe domain")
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


# --- field construction and the shared body canonicaliser ---------------------------------------


@dataclass(frozen=True)
class FieldMeta:
    """Per-field facts the browser knows and the wire body does not."""

    label: str
    type: str = "text"
    hidden: bool = False


def fields_from_pairs(
    pairs: Iterable[tuple[str, str]],
    *,
    antiforgery: Collection[str] = (),
    meta: Mapping[str, FieldMeta] | None = None,
    mask: Callable[[str], str] | None = None,
) -> list[PayloadField]:
    """``PayloadField`` list for ``(name, value)`` pairs, in submission order.

    Profile-declared anti-forgery fields are hashed by presence only (``value=None, present=True``):
    a rotated token leaves the hash unchanged, a removed one changes it. ``mask`` is applied to
    every name and value that is hashed (the worker passes its secret masker).
    """
    anti = set(antiforgery)
    known = meta or {}
    apply = mask or (lambda s: s)
    out: list[PayloadField] = []
    for name, value in pairs:
        info = known.get(name)
        if name in anti:
            out.append(
                PayloadField(
                    name=apply(name),
                    label=info.label if info else name,
                    type=info.type if info else "hidden",
                    hidden=info.hidden if info else True,
                    value=None,
                    present=True,
                )
            )
            continue
        out.append(
            PayloadField(
                name=apply(name),
                label=info.label if info else name,
                type=info.type if info else "text",
                hidden=info.hidden if info else False,
                value=apply(value),
            )
        )
    return out


def parse_form_body(content_type: str, body: bytes) -> list[tuple[str, str]] | None:
    """``(name, value)`` pairs of a form-urlencoded or multipart/form-data body, in order.

    The one parser the network guard and the worker share, so both body encodings canonicalise to
    the same ``fields[]`` and therefore the same hash. Anything unverifiable (other types, file
    parts, a missing boundary) returns ``None`` and the caller fails closed.
    """
    main = content_type.split(";", 1)[0].strip().lower()
    if main == "application/x-www-form-urlencoded":
        return parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)
    if main != "multipart/form-data" or "boundary=" not in content_type.lower():
        return None
    message = BytesParser(policy=_EMAIL_HTTP_POLICY).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\n\r\n" + body
    )
    if not message.is_multipart():
        return None
    pairs: list[tuple[str, str]] = []
    for part in message.iter_parts():
        disposition = part.get_content_disposition()
        name = part.get_param("name", header="content-disposition")
        if disposition != "form-data" or not isinstance(name, str) or part.get_filename():
            return None
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            return None
        pairs.append((name, payload.decode(part.get_content_charset() or "utf-8", "replace")))
    return pairs
