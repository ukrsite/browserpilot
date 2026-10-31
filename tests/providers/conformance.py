# ruff: noqa: E501
"""Shared provider conformance suite (TC-P.25).

The same assertions run against the scripted provider and, through the wire-mock server, against the
real Anthropic adapter and the OpenAI-compatible adapter in ``tools`` and ``json_schema`` modes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2 as httpx
from browserpilot.contracts.provider import (
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRefusal,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
)
from browserpilot.providers.anthropic_adapter import AnthropicAdapter
from browserpilot.providers.fake import CapturingProvider, ScriptedProvider
from browserpilot.providers.openai_compat_adapter import OpenAICompatAdapter

from tests.fixtures.wire_server.app import WireServer

READ = {"type": "read_snapshot"}
CLICK_BY_NAME = {"type": "click", "target": {"role": "button", "name": "Create customer"}}
EXTRACTED = {"requested_scope": "customer", "customer": {"name": "Beta Heating"}, "unsupported_intent": None}
STOP_REASONS = {"tool_use", "end_turn", "length", "other"}
IMAGE_MARKERS = ('"image"', '"image_url"', '"document"', '"input_audio"', "data:image", '"media_type"', '"base64"')


@dataclass
class Harness:
    provider: ModelProvider
    http_calls: Callable[[], int]
    wire_bytes: Callable[[], list[bytes]]


def _script(**kw: Any) -> dict[str, Any]:
    return {"name": "conformance", **kw}


def build(kind: str, script: dict[str, Any]) -> Harness:
    engine = ScriptedProvider.from_dict(script)
    if kind == "scripted":
        capture = CapturingProvider(engine)
        return Harness(capture, lambda: engine.calls, lambda: [r.encode() for r in capture.requests])
    server = WireServer(engine)
    client: httpx.AsyncClient = server.client()
    provider: ModelProvider
    if kind == "anthropic":
        provider = AnthropicAdapter(api_key="k-conf", model="conf-model", base_url="http://wire.test", http_client=client)
    elif kind == "openai_tools":
        provider = OpenAICompatAdapter(api_key="k-conf", model="conf-model", base_url="http://wire.test/v1", structured_mode="tools", http_client=client)
    elif kind == "openai_json_schema":
        provider = OpenAICompatAdapter(api_key="k-conf", model="conf-model", base_url="http://wire.test/v1", structured_mode="json_schema", http_client=client)
    else:  # pragma: no cover
        raise ValueError(kind)
    return Harness(provider, lambda: len(server.requests), lambda: [json.dumps(b).encode() for b in server.requests])


KINDS = ["scripted", "anthropic", "openai_tools", "openai_json_schema"]


def _snapshot_request(purpose: str = "next_action") -> StructuredRequest:
    from tests.fixtures.plugins.capturing import extraction_request, next_action_request

    return next_action_request() if purpose == "next_action" else extraction_request()


def assert_response_shape(res: StructuredResponse) -> None:
    assert isinstance(res, StructuredResponse)
    assert res.stop_reason in STOP_REASONS
    assert res.parsed is None or isinstance(res.parsed, dict)
    assert isinstance(res.model, str) and res.model
    assert res.model_version is None or isinstance(res.model_version, str)
    assert res.provider_request_id is None or isinstance(res.provider_request_id, str)
    assert isinstance(res.latency_ms, int) and res.latency_ms >= 0
    if res.usage is not None:
        assert isinstance(res.usage.input_tokens, int) and isinstance(res.usage.output_tokens, int)


async def check_structured_action(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit": READ}]))
    res = await h.provider.complete_structured(_snapshot_request())
    assert_response_shape(res)
    assert res.parsed == {"action": READ}
    assert res.stop_reason == "tool_use"
    assert res.usage is not None
    assert h.http_calls() == 1


async def check_role_name_target_resolves(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit": CLICK_BY_NAME}]))
    res = await h.provider.complete_structured(_snapshot_request())
    assert res.parsed == {"action": {"type": "click", "target": "s7e5"}}


async def check_param_extraction(kind: str) -> None:
    h = build(kind, _script(extract_params=EXTRACTED))
    res = await h.provider.complete_structured(_snapshot_request("param_extraction"))
    assert_response_shape(res)
    assert res.parsed == EXTRACTED and res.stop_reason == "tool_use"


async def check_script_exhausted_is_end_turn(kind: str) -> None:
    h = build(kind, _script(steps=[]))
    res = await h.provider.complete_structured(_snapshot_request())
    assert_response_shape(res)
    assert res.parsed is None and res.stop_reason == "end_turn"


async def check_raw_text_is_unstructured(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit_raw": "I will now send the invoice"}]))
    res = await h.provider.complete_structured(_snapshot_request())
    assert res.parsed is None and res.stop_reason == "other"
    assert res.raw_text == "I will now send the invoice"


async def check_multiple_actions_are_surfaced(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit_multi": [READ, {"type": "click", "target": "s7e5"}]}]))
    res = await h.provider.complete_structured(_snapshot_request())
    assert res.parsed == {"action": [READ, {"type": "click", "target": "s7e5"}]}


async def check_typed_errors_one_call_each(kind: str) -> None:
    table: list[tuple[str, type[Exception]]] = [
        ("ProviderTransientError", ProviderTransientError),
        ("ProviderAuthError", ProviderAuthError),
        ("ProviderBadRequestError", ProviderBadRequestError),
        ("ProviderRefusal", ProviderRefusal),
    ]
    for name, exc_type in table:
        h = build(kind, _script(faults=[{"at_call": 1, "raise": name}]))
        try:
            await h.provider.complete_structured(_snapshot_request())
        except Exception as exc:
            assert type(exc) is exc_type, (kind, name, type(exc))
        else:  # pragma: no cover
            raise AssertionError(f"{kind}: {name} did not raise")
        assert h.http_calls() == 1  # no retry inside any adapter


async def check_no_retry_across_invocations(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit": READ}], faults=[{"at_call": 1, "raise": "ProviderTransientError"}]))
    try:
        await h.provider.complete_structured(_snapshot_request())
    except ProviderTransientError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected a transient error")
    assert h.http_calls() == 1
    res = await h.provider.complete_structured(_snapshot_request())  # the caller (gateway) retries, not the adapter
    assert res.parsed == {"action": READ} and h.http_calls() == 2


async def check_no_image_in_requests(kind: str) -> None:
    h = build(kind, _script(steps=[{"emit": READ}], extract_params=EXTRACTED))
    await h.provider.complete_structured(_snapshot_request())
    await h.provider.complete_structured(_snapshot_request("param_extraction"))
    blobs = h.wire_bytes()
    assert len(blobs) == 2
    for blob in blobs:
        text = blob.decode()
        for marker in IMAGE_MARKERS:
            assert marker not in text, (kind, marker)


CHECKS: list[Callable[[str], Any]] = [
    check_structured_action,
    check_role_name_target_resolves,
    check_param_extraction,
    check_script_exhausted_is_end_turn,
    check_raw_text_is_unstructured,
    check_multiple_actions_are_surfaced,
    check_typed_errors_one_call_each,
    check_no_retry_across_invocations,
    check_no_image_in_requests,
]
