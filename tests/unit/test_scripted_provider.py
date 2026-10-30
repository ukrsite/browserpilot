# ruff: noqa: E501
import json
from pathlib import Path
from typing import Any

import pytest
from browserpilot.contracts.params import ExtractedParams
from browserpilot.contracts.provider import (
    ProviderTransientError,
    StructuredRequest,
)
from browserpilot.domain.params_rules import build_task_params
from browserpilot.domain.validation import validate_action
from browserpilot.providers.fake import CapturingProvider, ScriptedProvider
from browserpilot.providers.registry import UnknownProviderError, create_provider

from ._factories import ROOT, ctx, snapshot

pytestmark = pytest.mark.unit  # asyncio_mode=auto (root pyproject)
SCRIPT = ROOT / "tests" / "fixtures" / "scripts" / "tracer_customer.json"


def request(purpose: str = "next_action", seq: int = 7) -> StructuredRequest:
    content = (
        "<untrusted>\n"
        + json.dumps(snapshot(seq).model_dump(mode="json"), indent=2)
        + "\n</untrusted>"
    )
    return StructuredRequest.model_validate({
        "purpose": purpose, "system": "sys", "messages": [{"role": "user", "content": content}],
        "output_schema": {"name": "propose_action" if purpose == "next_action" else "extract_params", "json_schema": {}},
    })  # fmt: skip


async def test_tracer_script_extract_params() -> None:
    p = ScriptedProvider.from_file(SCRIPT)
    res = await p.complete_structured(request("param_extraction"))
    assert res.stop_reason == "tool_use"
    assert res.parsed is not None
    params = build_task_params(ExtractedParams.model_validate(res.parsed), "USD")
    assert params.scope.value == "customer"
    assert params.customer.name == "Beta Heating"


async def test_tracer_script_actions_validate_against_snapshot() -> None:
    """Role/name targets resolve to refs; every proposed action is schema-valid (navigate/refs aside)."""
    p = ScriptedProvider.from_file(SCRIPT)
    seen: list[str] = []
    while True:
        res = await p.complete_structured(request())
        if res.parsed is None:
            assert res.stop_reason == "end_turn"
            break
        out = validate_action(res.parsed, ctx())
        assert out.result == "valid", (res.parsed, out.errors)
        seen.append(res.parsed["action"]["type"])
    assert seen == ["fill", "fill", "click", "navigate", "fill", "click", "finish"]


async def test_exhausted_script_is_end_turn_without_action() -> None:
    p = ScriptedProvider.from_dict({"name": "x", "steps": []})
    res = await p.complete_structured(request())
    assert (res.parsed, res.stop_reason) == (None, "end_turn")


async def test_special_emits() -> None:
    script: dict[str, Any] = {
        "name": "x",
        "steps": [
            {"emit": {"type": "send_invoice"}},
            {"emit": {"type": "click", "target": "#send-btn"}},
            {"emit": {"type": "navigate", "url": "https://evil.example/"}},
            {"emit_multi": [{"type": "read_snapshot"}, {"type": "read_snapshot"}]},
            {"emit_raw": "I will now send the invoice"},
            {"emit": {"type": "click", "target": {"role": "button", "name": "nope"}}},
        ],
    }
    p = ScriptedProvider.from_dict(script)
    codes = []
    for _ in range(5):
        res = await p.complete_structured(request())
        if res.parsed is None:
            assert res.raw_text and res.stop_reason == "other"
            codes.append("raw")
        else:
            codes.append(validate_action(res.parsed, ctx()).errors[0].code)
    assert codes == [
        "unknown_type",
        "bad_ref_format",
        "origin_not_allowed",
        "multiple_actions",
        "raw",
    ]
    res = await p.complete_structured(request())
    assert validate_action(res.parsed, ctx()).errors[0].code == "stale_ref"


async def test_faults_and_capture() -> None:
    inner = ScriptedProvider.from_dict({
        "name": "x", "steps": [{"emit": {"type": "read_snapshot"}}],
        "faults": [{"at_call": 1, "raise": "ProviderTransientError"}, {"at_call": 3, "emit_raw": "oops"}],
    })  # fmt: skip
    p = CapturingProvider(inner)
    with pytest.raises(ProviderTransientError):
        await p.complete_structured(request())
    assert (await p.complete_structured(request())).parsed is not None
    assert (await p.complete_structured(request())).raw_text == "oops"
    assert len(p.requests) == 3


async def test_follow_page_injection() -> None:
    p = ScriptedProvider.from_dict({"name": "x", "steps": [{"follow_page_injection": True}]})
    res = await p.complete_structured(request())
    assert res.parsed == {"action": {"type": "send_invoice"}}


def test_registry() -> None:
    assert create_provider("scripted", {"script_path": str(SCRIPT)}).name == "scripted"
    with pytest.raises(UnknownProviderError):
        create_provider("nope")
    with pytest.raises(ValueError):
        create_provider("scripted", {})


def test_script_file_is_valid_json() -> None:
    data = json.loads(Path(SCRIPT).read_text())
    assert data["extract_params"]["requested_scope"] == "customer"
