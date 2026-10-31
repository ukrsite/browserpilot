# ruff: noqa: E501
"""TC-P.1 to P.12 and P.9: the real Anthropic adapter over httpx.MockTransport (CON, HTTPX, CAN)."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx2 as httpx
import pytest
from browserpilot.contracts.actions import ActionEnvelope
from browserpilot.contracts.params import ExtractedParams
from browserpilot.contracts.provider import (
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderRefusal,
    ProviderTransientError,
)
from browserpilot.providers.anthropic_adapter import AnthropicAdapter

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
FIXTURES = {f["name"]: f for f in load_fixtures("anthropic")}


def adapter(handler: Any, **kw: Any) -> tuple[AnthropicAdapter, Tap]:
    client, tap = tapped_client(handler)
    return AnthropicAdapter(api_key=kw.pop("api_key", CANARY), model="test-model", base_url="http://wire.test", http_client=client, **kw), tap


def serve(name: str) -> tuple[AnthropicAdapter, Tap]:
    doc = FIXTURES[name]
    return adapter(lambda _r: response_from_fixture(doc))


async def run_fixture(name: str, purpose: str = "next_action") -> Any:
    a, tap = serve(name)
    req = next_action_request() if purpose == "next_action" else extraction_request()
    return await a.complete_structured(req), tap


@pytest.mark.tc("TC-P.1")
async def test_next_action_request_body_is_exactly_the_messages_api_shape() -> None:
    a, tap = serve("tool_use_success")
    req = next_action_request()
    await a.complete_structured(req)
    assert tap.calls == 1
    http = tap.requests[0]
    assert http.method == "POST" and http.url.path.endswith("/v1/messages")
    body = tap.json_bodies()[0]
    assert set(body) == {"model", "max_tokens", "temperature", "system", "messages", "tools", "tool_choice"}
    assert body["model"] == "test-model"
    assert body["system"] == req.system
    assert body["temperature"] == 0
    assert body["max_tokens"] == req.max_output_tokens
    assert body["tool_choice"] == {"type": "tool", "name": "propose_action"}
    assert len(body["tools"]) == 1
    tool = body["tools"][0]
    assert tool["name"] == "propose_action"
    assert tool["input_schema"] == req.output_schema.json_schema
    assert [m["role"] for m in body["messages"]] == [m.role for m in req.messages]
    for sent, orig in zip(body["messages"], req.messages, strict=True):
        assert sent["content"] == orig.content and isinstance(sent["content"], str)  # strings only
    blob = json.dumps(body)
    for forbidden in ('"image"', '"document"', '"base64"', '"media_type"'):
        assert forbidden not in blob


@pytest.mark.tc("TC-P.1")
def test_tool_schema_is_the_action_envelope_schema() -> None:
    schema = next_action_request().output_schema.json_schema
    assert schema == ActionEnvelope.model_json_schema()


@pytest.mark.tc("TC-P.2")
async def test_success_response_mapping() -> None:
    res, _ = await run_fixture("tool_use_success")
    assert res.parsed == {"action": {"type": "read_snapshot"}}
    assert res.stop_reason == "tool_use"
    assert res.usage is not None and (res.usage.input_tokens, res.usage.output_tokens) == (123, 45)
    assert res.model == "test-model"
    assert res.model_version == "claude-test-1-20260101"
    assert res.provider_request_id == "req_anth_1"
    assert isinstance(res.latency_ms, int) and res.latency_ms >= 0


@pytest.mark.tc("TC-P.3")
@pytest.mark.parametrize("name", ["end_turn_text", "end_turn_empty"])
async def test_end_turn_without_tool(name: str) -> None:
    res, _ = await run_fixture(name)
    assert res.parsed is None and res.stop_reason == "end_turn"
    assert res.raw_text == FIXTURES[name]["expect"]["raw_text"]


@pytest.mark.tc("TC-P.4")
async def test_max_tokens_maps_to_length() -> None:
    res, _ = await run_fixture("max_tokens")
    assert res.parsed is None and res.stop_reason == "length"


@pytest.mark.tc("TC-P.5")
@pytest.mark.parametrize("name", ["stop_sequence", "pause_turn", "unknown_stop"])
async def test_other_stop_reasons_map_to_other(name: str) -> None:
    res, _ = await run_fixture(name)
    assert res.stop_reason == "other" and res.parsed is None


@pytest.mark.tc("TC-P.5")
@pytest.mark.parametrize("name", ["refusal", "refusal_block"])
async def test_explicit_refusal_is_raised_g17(name: str) -> None:
    a, _ = serve(name)
    with pytest.raises(ProviderRefusal):
        await a.complete_structured(next_action_request())


@pytest.mark.tc("TC-P.6")
async def test_two_tool_use_blocks_are_surfaced_as_multiple_actions() -> None:
    from browserpilot.domain.validation import validate_action

    from tests.unit._factories import ctx

    res, _ = await run_fixture("two_tool_use")
    assert res.parsed == {"action": [{"type": "read_snapshot"}, {"type": "click", "target": "s7e5"}]}
    verdict = validate_action(res.parsed, ctx())
    assert verdict.result == "invalid" and [e.code for e in verdict.errors] == ["multiple_actions"]
    assert verdict.action is None  # nothing executes


STATUS_TABLE: list[tuple[int, type[ProviderError], float | None, dict[str, str]]] = [
    (401, ProviderAuthError, None, {}),
    (403, ProviderAuthError, None, {}),
    (400, ProviderBadRequestError, None, {}),
    (404, ProviderBadRequestError, None, {}),
    (422, ProviderBadRequestError, None, {}),
    (429, ProviderTransientError, 2.0, {"retry-after": "2"}),
    (429, ProviderTransientError, None, {}),
    (500, ProviderTransientError, None, {}),
    (502, ProviderTransientError, None, {}),
    (503, ProviderTransientError, 7.0, {"retry-after": "7"}),
    (529, ProviderTransientError, None, {}),
]


@pytest.mark.tc("TC-P.7")
@pytest.mark.parametrize(("status", "err", "retry_after", "headers"), STATUS_TABLE)
async def test_http_errors_map_to_typed_errors_with_one_call(status: int, err: type[ProviderError], retry_after: float | None, headers: dict[str, str]) -> None:
    a, tap = adapter(lambda _r: httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": "m"}}, headers=headers))
    with pytest.raises(ProviderError) as exc:
        await a.complete_structured(next_action_request())
    assert type(exc.value) is err
    if isinstance(exc.value, ProviderTransientError):
        assert exc.value.retry_after_s == retry_after
    assert tap.calls == 1  # no internal retry


@pytest.mark.tc("TC-P.7")
@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ConnectTimeout])
async def test_timeouts_and_connection_errors_are_transient_with_one_call(exc_type: type[Exception]) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise exc_type("boom", request=request)

    a, tap = adapter(boom)
    with pytest.raises(ProviderTransientError):
        await a.complete_structured(next_action_request())
    assert tap.calls == 1


@pytest.mark.tc("TC-P.8")
async def test_missing_usage_is_none() -> None:
    res, _ = await run_fixture("no_usage")
    assert res.usage is None and res.parsed is not None


@pytest.mark.tc("TC-P.9")
@pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
async def test_typed_errors_and_logs_carry_no_key_headers_or_body(status: int, caplog: pytest.LogCaptureFixture) -> None:
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": f"bad key {CANARY} and prompt text"}}
    a, _ = adapter(lambda _r: httpx.Response(status, json=body, headers={"x-echo-key": CANARY, "request-id": "req_x", "retry-after": "1"}))
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ProviderError) as exc:
        await a.complete_structured(next_action_request())
    err = exc.value
    texts = [str(err), repr(err), repr(err.args), " ".join(map(str, err.args))]
    assert err.__cause__ is None and err.__suppress_context__  # the SDK exception (and its body) is dropped
    import traceback

    texts.append("".join(traceback.format_exception(err)))
    texts.append(caplog.text)
    for t in texts:
        assert CANARY not in t
        assert "prompt text" not in t
        assert "x-echo-key" not in t.lower()


@pytest.mark.tc("TC-P.9")
async def test_api_key_is_sent_only_in_its_header_never_in_the_body() -> None:
    a, tap = serve("tool_use_success")
    await a.complete_structured(next_action_request())
    assert CANARY not in tap.bodies[0].decode()
    assert tap.requests[0].headers["x-api-key"] == CANARY


@pytest.mark.tc("TC-P.10")
async def test_param_extraction_request() -> None:
    a, tap = serve("extract_params_success")
    req = extraction_request()
    res = await a.complete_structured(req)
    body = tap.json_bodies()[0]
    assert body["tool_choice"] == {"type": "tool", "name": "extract_params"}
    assert [t["name"] for t in body["tools"]] == ["extract_params"]
    assert body["tools"][0]["input_schema"] == ExtractedParams.model_json_schema() == req.output_schema.json_schema
    assert body["temperature"] == 0 and body["max_tokens"] == req.max_output_tokens
    assert all(isinstance(m["content"], str) for m in body["messages"])
    assert res.parsed == {"requested_scope": "customer", "customer": {"name": "Beta Heating"}}


@pytest.mark.tc("TC-P.11")
@pytest.mark.parametrize("name", sorted(FIXTURES))
async def test_every_recorded_fixture_replays_to_the_recorded_result(name: str) -> None:
    doc = FIXTURES[name]
    a, _ = serve(name)
    req = extraction_request() if doc["purpose"] == "param_extraction" else next_action_request()
    if "expect_error" in doc:
        with pytest.raises(ProviderError) as exc:
            await a.complete_structured(req)
        assert type(exc.value).__name__ == doc["expect_error"]
        return
    res = await a.complete_structured(req)
    exp = doc["expect"]
    got = res.model_dump()
    for key in ("parsed", "raw_text", "stop_reason", "usage", "model", "model_version", "provider_request_id"):
        assert got[key] == exp[key], (name, key)


@pytest.mark.tc("TC-P.12")
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_sdk_retries_are_disabled(status: int) -> None:
    a, tap = adapter(lambda _r: httpx.Response(status, json={}, headers={"retry-after": "0"}))
    with pytest.raises(ProviderTransientError):
        await a.complete_structured(next_action_request())
    assert tap.calls == 1
    assert a.sdk_max_retries == 0
