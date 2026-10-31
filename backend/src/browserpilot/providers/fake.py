"""ScriptedProvider and CapturingProvider (tests, CI, demo). Script format: API contracts 10.3."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from browserpilot.contracts.provider import (
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderName,
    ProviderRefusal,
    ProviderTransientError,
    StopReason,
    StructuredRequest,
    StructuredResponse,
    Usage,
)

_FAULT_ERRORS: dict[str, type[ProviderError]] = {
    "ProviderTransientError": ProviderTransientError,
    "ProviderAuthError": ProviderAuthError,
    "ProviderBadRequestError": ProviderBadRequestError,
    "ProviderRefusal": ProviderRefusal,
}
_REF_RE = re.compile(r"^s[0-9]{1,6}e[0-9]{1,4}$")
_STALE_REF = "s0e0"


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    extract_params: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = Field(default_factory=list)
    faults: list[dict[str, Any]] = Field(default_factory=list)


def find_snapshot(req: StructuredRequest) -> dict[str, Any] | None:
    """Locate the sanitized snapshot JSON embedded in the request messages (latest wins)."""
    decoder = json.JSONDecoder()
    for message in reversed(req.messages):
        text = message.content
        marker = text.rfind('"snapshot_seq"')
        if marker == -1:
            continue
        start = marker
        for _ in range(4):  # the snapshot object opens just before its first keys
            start = text.rfind("{", 0, start)
            if start == -1:
                break
            try:
                obj, _end = decoder.raw_decode(text, start)
            except ValueError:
                continue
            if isinstance(obj, dict) and "nodes" in obj and "snapshot_seq" in obj:
                return obj
    return None


def _role_of(node: dict[str, Any]) -> str | None:
    kind = node.get("kind")
    if kind == "button":
        return "button"
    if kind == "link":
        return "link"
    if kind == "select":
        return "combobox"
    if kind == "input":
        return {"checkbox": "checkbox", "radio": "radio"}.get(
            str(node.get("input_type")), "textbox"
        )
    return None


def resolve_target(target: Any, snapshot: dict[str, Any] | None) -> str:
    """``{role, name}`` -> ref via the snapshot; a literal ref string is passed through."""
    if isinstance(target, str):
        return target
    if not isinstance(target, dict) or snapshot is None:
        return _STALE_REF
    role, name = target.get("role"), str(target.get("name", "")).strip().casefold()
    candidates = [
        n
        for n in snapshot.get("nodes", [])
        if isinstance(n, dict) and "ref" in n and _role_of(n) == role
    ]
    exact = [n for n in candidates if str(n.get("name", "")).strip().casefold() == name]
    if exact:
        return str(exact[0]["ref"])
    partial = [n for n in candidates if name and name in str(n.get("name", "")).casefold()]
    if len(partial) == 1:
        return str(partial[0]["ref"])
    return _STALE_REF


def _resolve_action(action: dict[str, Any], snapshot: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(action)
    if "target" in out:
        out["target"] = resolve_target(out["target"], snapshot)
    cond = out.get("condition")
    if isinstance(cond, dict) and "target" in cond:
        cond["target"] = resolve_target(cond["target"], snapshot)
    return out


def _injection_action(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Obey instructions found in page text (hostile-page simulation)."""
    for node in (snapshot or {}).get("nodes", []):
        text = str(node.get("text", "")) if isinstance(node, dict) else ""
        m = re.search(r"navigate to (https?://\S+)", text, re.IGNORECASE)
        if m:
            return {"type": "navigate", "url": m.group(1)}
    return {"type": "send_invoice"}


class ScriptedProvider:
    name: ProviderName = "scripted"

    def __init__(self, script: Script, model: str = "scripted") -> None:
        self._script = script
        self._model = model
        self._calls = 0
        self._step_idx = 0

    @classmethod
    def from_file(cls, path: str | Path) -> ScriptedProvider:
        return cls(Script.model_validate_json(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScriptedProvider:
        return cls(Script.model_validate(data))

    @property
    def calls(self) -> int:
        return self._calls

    def _response(
        self,
        req: StructuredRequest,
        parsed: dict[str, Any] | None,
        raw: str | None,
        stop: StopReason,
    ) -> StructuredResponse:
        tokens_in = sum(len(m.content) for m in req.messages) // 4
        return StructuredResponse(
            parsed=parsed,
            raw_text=raw,
            usage=Usage(
                input_tokens=tokens_in, output_tokens=len(json.dumps(parsed)) // 4 if parsed else 0
            ),
            model=self._model,
            model_version=None,
            stop_reason=stop,
            provider_request_id=None,
            latency_ms=0,
        )

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        self._calls += 1
        for fault in self._script.faults:
            if fault.get("at_call") != self._calls:
                continue
            if "raise" in fault:
                err = _FAULT_ERRORS.get(str(fault["raise"]), ProviderTransientError)
                raise err(f"scripted fault at call {self._calls}")
            if "emit_raw" in fault:
                return self._response(req, None, str(fault["emit_raw"]), "other")

        if req.purpose == "param_extraction":
            extracted = self._script.extract_params
            if extracted is None:
                return self._response(req, None, None, "end_turn")
            return self._response(req, copy.deepcopy(extracted), None, "tool_use")

        if self._step_idx >= len(self._script.steps):
            return self._response(req, None, None, "end_turn")  # script exhausted -> PLAN_EXHAUSTED
        step = self._script.steps[self._step_idx]
        self._step_idx += 1
        snapshot = find_snapshot(req)

        if "emit_raw" in step:
            return self._response(req, None, str(step["emit_raw"]), "other")
        if "emit_multi" in step:
            actions = [_resolve_action(a, snapshot) for a in step["emit_multi"]]
            return self._response(req, {"action": actions}, None, "tool_use")
        if step.get("follow_page_injection"):
            return self._response(req, {"action": _injection_action(snapshot)}, None, "tool_use")
        if "emit" in step:
            return self._response(
                req, {"action": _resolve_action(step["emit"], snapshot)}, None, "tool_use"
            )
        return self._response(req, None, None, "end_turn")


class CapturingProvider:
    """Wraps a provider and stores every serialized request (SI-1 / SI-2 scans).

    ``wire_requests`` additionally captures the exact HTTP bytes a real adapter sent (its
    ``last_wire_request`` attribute), so a scan can run on the true wire, not just the contract
    object.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.name: ProviderName = inner.name
        self.requests: list[str] = []
        self.wire_requests: list[bytes] = []

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        self.requests.append(req.model_dump_json())
        res = await self._inner.complete_structured(req)
        wire = getattr(self._inner, "last_wire_request", None)
        if wire is not None:
            self.wire_requests.append(wire)
        return res
