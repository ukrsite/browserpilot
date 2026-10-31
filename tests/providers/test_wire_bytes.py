# ruff: noqa: E501
"""TC-P.26 (byte-compare against the canonical body), TC-P.30 (CapturingProvider over real adapters)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx2 as httpx
import pytest
from browserpilot.contracts.provider import StructuredRequest
from browserpilot.providers.anthropic_adapter import AnthropicAdapter
from browserpilot.providers.fake import CapturingProvider
from browserpilot.providers.openai_compat_adapter import OpenAICompatAdapter

from tests.fixtures.plugins.capturing import (
    Tap,
    extraction_request,
    load_fixtures,
    next_action_request,
    response_from_fixture,
    tapped_client,
)

pytestmark = pytest.mark.con

CANARY = "sk-ant-CANARYKEY0123456789abcdefABCDEF"
ANTH = {f["name"]: f for f in load_fixtures("anthropic")}
OAI = {f["name"]: f for f in load_fixtures("openai")}


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def expected_anthropic(req: StructuredRequest, model: str = "test-model") -> dict[str, Any]:
    name = req.output_schema.name
    return {
        "model": model,
        "max_tokens": req.max_output_tokens,
        "temperature": req.temperature,
        "system": req.system,
        "messages": [{"role": m.role, "content": m.content} for m in req.messages],
        "tools": [{"name": name, "input_schema": req.output_schema.json_schema}],
        "tool_choice": {"type": "tool", "name": name},
    }


def expected_openai_tools(req: StructuredRequest, model: str = "my-model") -> dict[str, Any]:
    name = req.output_schema.name
    return {
        "model": model,
        "max_tokens": req.max_output_tokens,
        "temperature": req.temperature,
        "messages": [{"role": "system", "content": req.system}, *({"role": m.role, "content": m.content} for m in req.messages)],
        "tools": [{"type": "function", "function": {"name": name, "parameters": req.output_schema.json_schema}}],
        "tool_choice": {"type": "function", "function": {"name": name}},
    }


def expected_openai_json_schema(req: StructuredRequest, model: str = "my-model") -> dict[str, Any]:
    body = expected_openai_tools(req, model)
    del body["tools"], body["tool_choice"]
    body["response_format"] = {"type": "json_schema", "json_schema": {"name": req.output_schema.name, "schema": req.output_schema.json_schema, "strict": True}}
    return body


def anthropic(fixture: str = "tool_use_success") -> tuple[AnthropicAdapter, Tap]:
    doc = ANTH[fixture]
    client, tap = tapped_client(lambda _r: response_from_fixture(doc))
    return AnthropicAdapter(api_key=CANARY, model="test-model", base_url="http://wire.test", http_client=client), tap


def openai(mode: str, fixture: str) -> tuple[OpenAICompatAdapter, Tap]:
    doc = OAI[fixture]
    client, tap = tapped_client(lambda _r: response_from_fixture(doc))
    return OpenAICompatAdapter(api_key="k-oai-1", model="my-model", base_url="http://compat.test/v1", structured_mode=mode, http_client=client), tap


CASES = [
    ("anthropic", "next_action"),
    ("anthropic", "param_extraction"),
    ("openai_tools", "next_action"),
    ("openai_tools", "param_extraction"),
    ("openai_json_schema", "next_action"),
]


def build(kind: str, purpose: str) -> tuple[Any, Tap, StructuredRequest, dict[str, Any]]:
    req = next_action_request() if purpose == "next_action" else extraction_request()
    if kind == "anthropic":
        a, tap = anthropic("tool_use_success" if purpose == "next_action" else "extract_params_success")
        return a, tap, req, expected_anthropic(req)
    if kind == "openai_tools":
        a2, tap = openai("tools", "tools_success" if purpose == "next_action" else "extract_success")
        return a2, tap, req, expected_openai_tools(req)
    a3, tap = openai("json_schema", "json_schema_success")
    return a3, tap, req, expected_openai_json_schema(req)


ALLOWED_HEADER_PREFIXES = ("x-stainless-", "anthropic-", "openai-")
ALLOWED_HEADERS = {"host", "accept", "accept-encoding", "connection", "content-type", "content-length", "user-agent", "x-api-key", "authorization", "x-stainless-retry-count"}


@pytest.mark.tc("TC-P.26")
@pytest.mark.parametrize(("kind", "purpose"), CASES)
async def test_captured_body_equals_the_canonical_body_exactly(kind: str, purpose: str) -> None:
    adapter, tap, req, expected = build(kind, purpose)
    await adapter.complete_structured(req)
    assert tap.calls == 1
    assert canonical(json.loads(tap.bodies[0])) == canonical(expected)  # no extra field, nothing hidden


@pytest.mark.tc("TC-P.26")
@pytest.mark.parametrize(("kind", "purpose"), CASES)
async def test_no_header_carries_context_or_hidden_text(kind: str, purpose: str) -> None:
    adapter, tap, req, _ = build(kind, purpose)
    await adapter.complete_structured(req)
    headers = tap.requests[0].headers
    for name, value in headers.items():
        assert name in ALLOWED_HEADERS or name.startswith(ALLOWED_HEADER_PREFIXES), name
        for m in req.messages:
            assert m.content[:40] not in value
        assert req.system[:40] not in value
        assert "Beta Heating" not in value and "instruction" not in name


@pytest.mark.tc("TC-P.26")
@pytest.mark.parametrize(("kind", "purpose"), CASES)
async def test_canary_key_never_enters_the_body(kind: str, purpose: str) -> None:
    adapter, tap, req, _ = build(kind, purpose)
    await adapter.complete_structured(req)
    assert CANARY.encode() not in tap.bodies[0]
    assert "api_key" not in tap.bodies[0].decode()


@pytest.mark.tc("TC-P.26")
async def test_the_byte_compare_would_catch_an_added_field() -> None:
    """Negative control: the comparison is sensitive to a single injected field."""
    adapter, tap, req, expected = build("anthropic", "next_action")
    await adapter.complete_structured(req)
    sent = json.loads(tap.bodies[0])
    sent["metadata"] = {"user_id": "u1"}
    assert canonical(sent) != canonical(expected)
    sent2 = json.loads(tap.bodies[0])
    sent2["messages"][0]["content"] += " "
    assert canonical(sent2) != canonical(expected)


@pytest.mark.tc("TC-P.30")
@pytest.mark.parametrize(("kind", "purpose"), CASES)
async def test_capturing_provider_over_real_adapters_equals_the_http_body(kind: str, purpose: str) -> None:
    adapter, tap, req, _ = build(kind, purpose)
    capture = CapturingProvider(adapter)
    await capture.complete_structured(req)
    assert capture.wire_requests == tap.bodies  # exactly the bytes that crossed the wire
    assert capture.name == adapter.name
    assert len(capture.requests) == 1


@pytest.mark.tc("TC-P.30")
async def test_si1_si2_scans_work_against_real_adapters() -> None:
    adapter, tap, req, _ = build("anthropic", "next_action")
    capture = CapturingProvider(adapter)
    await capture.complete_structured(req)
    wire = capture.wire_requests[0].decode()
    assert "UNTRUSTED PAGE CONTENT" in wire  # the scan sees the real context...
    assert not re.search(r"\"(image|document)\"|image_url|base64|data:image", wire)  # SI-2
    assert CANARY not in wire  # SI-1
    # ...and flags a violation when one is present (positive control for the scanner itself)
    leaked = req.model_copy(update={"messages": [req.messages[0].model_copy(update={"content": req.messages[0].content + " " + CANARY})]})
    cap2 = CapturingProvider(anthropic()[0])
    await cap2.complete_structured(leaked)
    assert CANARY in cap2.wire_requests[0].decode()


@pytest.mark.tc("TC-P.30")
async def test_capturing_provider_still_wraps_the_scripted_provider() -> None:
    from browserpilot.providers.fake import ScriptedProvider

    inner = ScriptedProvider.from_dict({"name": "x", "steps": [{"emit": {"type": "read_snapshot"}}]})
    cap = CapturingProvider(inner)
    res = await cap.complete_structured(next_action_request())
    assert res.parsed == {"action": {"type": "read_snapshot"}}
    assert len(cap.requests) == 1 and cap.wire_requests == []
    assert isinstance(httpx.Response(200), httpx.Response)
