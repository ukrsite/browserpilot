"""ScriptedProvider and CapturingProvider (tests, CI, demo). Script format: API contracts 10.3.

S7b adds the barrier hook (plan S7b, "barriers.py adds the named KILL barrier points"): a script
step (or fault) may carry ``"barrier": "<name>"``. When the provider reaches it, it creates
``$BP_ORCH_BARRIER_DIR/<name>.hit``, then waits: ``<name>.go`` continues the step, ``<name>.exit``
makes the process exit mid-run at exactly that point (crash-point matrix, TC-12.* / TC-24.9 /
TC-I.20). The provider stays a deterministic test fixture: no network, only the mounted directory
as the coordination channel.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import os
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

# SP (plan S7a): a select option written as ``$customer_id`` / ``$job_id`` resolves to the id
# *this run* created (plan_state.created_records, falling back to find_customer) instead of a
# hardcoded literal, so replaying one script for a second task on the same profile selects its
# own records, not the first task's (TC-21.8). Unresolved markers stay literal -- the failure is
# then visible, never silent.
_MARKER_KINDS = {"$customer_id": "customer", "$job_id": "job"}
_PLAN_STATE_RE = re.compile(r"## Plan state \(computed by code\)\n(.*?)\n## ", re.S)

_FAULT_ERRORS: dict[str, type[ProviderError]] = {
    "ProviderTransientError": ProviderTransientError,
    "ProviderAuthError": ProviderAuthError,
    "ProviderBadRequestError": ProviderBadRequestError,
    "ProviderRefusal": ProviderRefusal,
}
_REF_RE = re.compile(r"^s[0-9]{1,6}e[0-9]{1,4}$")
_STALE_REF = "s0e0"

# Test-fixture default only: BP_ORCH_BARRIER_DIR always overrides it; the fake never runs in prod.
_BARRIER_DIR_DEFAULT = "/tmp/bp-barriers"  # noqa: S108
_BARRIER_POLL_S = 0.05


async def _barrier(name: str) -> None:
    """Park at a named barrier point (docstring); stdlib + filesystem only, per contract C2.

    The marker file is re-created on every poll, not just on arrival. The barrier directory is a
    bind mount in the test stack, and that channel can drop a file-creation event: observed
    directly on macOS virtiofs (2026-11-07 S7b freeze hunt) a parked provider touched its ``.hit``
    marker that the host-side waiter then never saw -- minutes later it was still absent from the
    real filesystem. A retried ``open(O_CREAT)`` each tick reaches the host through the mount
    server regardless of notification delivery, so a lost create delays the signal by one poll
    instead of hanging the run forever.
    """
    d = Path(os.environ.get("BP_ORCH_BARRIER_DIR", _BARRIER_DIR_DEFAULT))
    with contextlib.suppress(OSError):
        d.mkdir(parents=True, exist_ok=True)
    hit = d / f"{name}.hit"
    hit.touch()
    while True:
        # The kill must win whenever it was armed, even if the release marker landed during the
        # same sleep tick (a test arms .exit then .go milliseconds apart): checking .go as the loop
        # condition first would let the release mask the kill and the crash would be lost.
        with contextlib.suppress(OSError):
            hit.touch()  # propagation insurance, see the docstring
        if (d / f"{name}.exit").exists():
            os._exit(0)  # the KILL point: no cleanup, exactly where a SIGKILL would land
        if (d / f"{name}.go").exists():
            break
        await asyncio.sleep(_BARRIER_POLL_S)


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    extract_params: dict[str, Any] | None = None
    # S7a (SP:custom): instruction-conditional extraction -- rules are tried in order; a rule
    # matches when every string in ``contains`` occurs in the request text (none = catch-all).
    extract_by_instruction: list[dict[str, Any]] = Field(default_factory=list)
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


def plan_state_of(req: StructuredRequest) -> dict[str, Any]:
    """The ``Plan state (computed by code)`` section body (the only code-computed JSON there)."""
    for message in req.messages:
        m = _PLAN_STATE_RE.search(message.content)
        if m is None:
            continue
        with contextlib.suppress(ValueError):
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
    return {}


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


def _record_ids(req: StructuredRequest) -> dict[str, str]:
    """kind -> id for the markers: ``created_records``, else ``find_customer.customer_id``."""
    state = plan_state_of(req)
    out: dict[str, str] = {}
    for rec in state.get("created_records") or []:
        if isinstance(rec, dict) and str(rec.get("id", "")).isdigit():
            out[str(rec.get("kind"))] = str(rec["id"])
    if "customer" not in out:
        found = state.get("find_customer")
        cid = found.get("customer_id") if isinstance(found, dict) else None
        if isinstance(cid, str) and cid.isdigit():
            out["customer"] = cid
    return out


def _expand_markers(action: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    option = action.get("option")
    if isinstance(option, str) and option in _MARKER_KINDS:
        value = ids.get(_MARKER_KINDS[option])
        if value is not None:
            action["option"] = value  # unresolved markers stay literal: a visible miss, not silence
    return action


def _resolve_action(
    action: dict[str, Any], snapshot: dict[str, Any] | None, ids: dict[str, str] | None = None
) -> dict[str, Any]:
    out = copy.deepcopy(action)
    if "target" in out:
        out["target"] = resolve_target(out["target"], snapshot)
    cond = out.get("condition")
    if isinstance(cond, dict) and "target" in cond:
        cond["target"] = resolve_target(cond["target"], snapshot)
    if ids is not None:
        _expand_markers(out, ids)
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
        self._last_seq: int | None = None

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
            # SP:delay (plan S7a): a {"sleep": s} entry with no at_call fires on every call whose
            # purpose matches (or is unset); an at_call entry fires on the call number, and with a
            # purpose given only when that call's purpose matches (extraction faults must not hit
            # later step-proposal calls of the same run).
            if "sleep" in fault and (
                fault.get("at_call") == self._calls
                or ("at_call" not in fault and fault.get("purpose") in (None, req.purpose))
            ):
                await asyncio.sleep(float(fault["sleep"]))
            # SP:outage: a {"raise": e, "purpose": p} entry with no at_call fires on EVERY call of
            # that purpose -- the whole-call outage must not depend on the global call numbering a
            # concurrent scheduler produces (TC-N.11); no-purpose entries keep at_call semantics.
            if (
                "raise" in fault
                and "at_call" not in fault
                and "sleep" not in fault
                and "barrier" not in fault
                and "emit_raw" not in fault
                and fault.get("purpose") is not None
                and fault["purpose"] == req.purpose
            ):
                err = _FAULT_ERRORS.get(str(fault["raise"]), ProviderTransientError)
                raise err(f"scripted fault on every {req.purpose} call")
            if fault.get("at_call") != self._calls:
                continue
            if fault.get("purpose") not in (None, req.purpose):
                continue
            if "barrier" in fault:
                await _barrier(str(fault["barrier"]))
            if "raise" in fault:
                err = _FAULT_ERRORS.get(str(fault["raise"]), ProviderTransientError)
                raise err(f"scripted fault at call {self._calls}")
            if "emit_raw" in fault:
                return self._response(req, None, str(fault["emit_raw"]), "other")

        if req.purpose == "param_extraction":
            extracted = self._script.extract_params
            if extracted is None:
                text = " ".join(m.content for m in req.messages)
                for rule in self._script.extract_by_instruction:
                    needles = rule.get("contains", [])
                    needles = [needles] if isinstance(needles, str) else list(needles)
                    if all(n in text for n in needles):
                        return self._response(req, copy.deepcopy(rule["params"]), None, "tool_use")
                return self._response(req, None, None, "end_turn")
            return self._response(req, copy.deepcopy(extracted), None, "tool_use")

        snapshot = find_snapshot(req)
        seq = snapshot.get("snapshot_seq") if isinstance(snapshot, dict) else None
        if isinstance(seq, int):
            if self._last_seq is not None and seq < self._last_seq and self._step_idx:
                # The snapshot sequence restarted: the worker opened a fresh context, i.e. a new
                # task run against this same provider process. Replay the script from the top so a
                # multi-task test (two tasks, one orchestrator) sees its second run step-by-step.
                self._step_idx = 0
            self._last_seq = seq
        if self._step_idx >= len(self._script.steps):
            return self._response(req, None, None, "end_turn")  # script exhausted -> PLAN_EXHAUSTED
        step = self._script.steps[self._step_idx]
        self._step_idx += 1

        if "barrier" in step:
            # Parked at the provider call that proposes this step: the crash lands after the
            # PREVIOUS step's result commit and before this step's dispatch -- the gap the
            # SQL-poll barriers cannot hit exactly. For mid-execution points use the worker
            # TAP delay (fixtures/kill.py).
            await _barrier(str(step["barrier"]))
        if "emit_raw" in step:
            return self._response(req, None, str(step["emit_raw"]), "other")
        if "emit_multi" in step:
            ids = _record_ids(req)
            actions = [_resolve_action(a, snapshot, ids) for a in step["emit_multi"]]
            return self._response(req, {"action": actions}, None, "tool_use")
        if step.get("follow_page_injection"):
            return self._response(req, {"action": _injection_action(snapshot)}, None, "tool_use")
        if "emit" in step:
            return self._response(
                req,
                {"action": _resolve_action(step["emit"], snapshot, _record_ids(req))},
                None,
                "tool_use",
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
