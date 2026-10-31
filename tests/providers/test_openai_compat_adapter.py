# ruff: noqa: E501
"""TC-P.13 to P.18, P.21 to P.23: the OpenAI-compatible adapter over httpx.MockTransport (CON, HTTPX)."""

from __future__ import annotations

import json
from typing import Any

import httpx2 as httpx
import pytest
from browserpilot.contracts.provider import (
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderRefusal,
    ProviderTemperatureUnsupported,
    ProviderTransientError,
)
from browserpilot.domain.validation import validate_action
from browserpilot.providers.openai_compat_adapter import OpenAICompatAdapter

from tests.fixtures.plugins.capturing import (
    Tap,
    extraction_request,
    load_fixtures,
    next_action_request,
    response_from_fixture,
    tapped_client,
)
from tests.unit._factories import ctx

pytestmark = pytest.mark.con

FIXTURES = {f["name"]: f for f in load_fixtures("openai")}
BASE = "http://compat.test/v1"


def adapter(handler: Any, mode: str = "tools", model: str = "my-model", **kw: Any) -> tuple[OpenAICompatAdapter, Tap]:
    client, tap = tapped_client(handler)
    return OpenAICompatAdapter(api_key="k-test-0001", model=model, base_url=BASE, structured_mode=mode, http_client=client, **kw), tap


def serve(name: str) -> tuple[OpenAICompatAdapter, Tap]:
    doc = FIXTURES[name]
    return adapter(lambda _r: response_from_fixture(doc), mode=doc["mode"])


@pytest.mark.tc("TC-P.13")
async def test_tools_mode_request_body_and_custom_base_url() -> None:
    a, tap = serve("tools_success")
    req = next_action_request()
    await a.complete_structured(req)
    assert tap.calls == 1
    http = tap.requests[0]
    assert str(http.url) == f"{BASE}/chat/completions"
    body = tap.json_bodies()[0]
    assert set(body) == {"model", "messages", "temperature", "max_tokens", "tools", "tool_choice"}
    assert body["model"] == "my-model"
    assert body["temperature"] == 0
    assert body["max_tokens"] == req.max_output_tokens
    assert body["messages"][0] == {"role": "system", "content": req.system}
    assert [m["role"] for m in body["messages"][1:]] == [m.role for m in req.messages]
    for m in body["messages"]:
        assert isinstance(m["content"], str)  # strings only: no image parts
    assert len(body["tools"]) == 1 and body["tools"][0]["type"] == "function"
    fn = body["tools"][0]["function"]
    assert fn["name"] == "propose_action" and fn["parameters"] == req.output_schema.json_schema
    assert body["tool_choice"] == {"type": "function", "function": {"name": "propose_action"}}
    blob = json.dumps(body)
    for forbidden in ("image_url", '"image"', '"input_audio"', "data:image"):
        assert forbidden not in blob


@pytest.mark.tc("TC-P.14")
async def test_tool_call_arguments_string_is_parsed() -> None:
    a, _ = serve("tools_success")
    res = await a.complete_structured(next_action_request())
    assert res.parsed == {"action": {"type": "read_snapshot"}}
    assert res.stop_reason == "tool_use"
    assert res.usage is not None and (res.usage.input_tokens, res.usage.output_tokens) == (100, 20)
    assert res.model == "my-model" and res.model_version == "gpt-test-2026"
    assert res.provider_request_id == "req_oai_1"


@pytest.mark.tc("TC-P.15")
async def test_unparseable_arguments_is_not_a_provider_error() -> None:
    a, _ = serve("bad_json_args")
    res = await a.complete_structured(next_action_request())  # no exception
    assert res.parsed is None and res.raw_text == "{not json" and res.stop_reason == "other"
    verdict = validate_action(res.parsed, ctx())
    assert verdict.result == "invalid" and verdict.action is None


@pytest.mark.tc("TC-P.15")
async def test_schema_invalid_arguments_become_an_invalid_step() -> None:
    a, _ = serve("schema_invalid_args")
    res = await a.complete_structured(next_action_request())
    assert res.parsed == {"action": {"type": "send_invoice"}}
    verdict = validate_action(res.parsed, ctx())
    assert verdict.result == "invalid" and [e.code for e in verdict.errors] == ["unknown_type"]


@pytest.mark.tc("TC-P.16")
@pytest.mark.parametrize("name", ["stop_empty", "stop_text"])
async def test_stop_without_tool_call_is_end_turn(name: str) -> None:
    a, _ = serve(name)
    res = await a.complete_structured(next_action_request())
    assert res.parsed is None and res.stop_reason == "end_turn"
    assert res.raw_text == FIXTURES[name]["expect"]["raw_text"]


@pytest.mark.tc("TC-P.17")
async def test_length_content_filter_and_unknown_finish() -> None:
    res, _ = (await serve("length")[0].complete_structured(next_action_request())), None
    assert res.stop_reason == "length" and res.parsed is None
    with pytest.raises(ProviderRefusal):
        await serve("content_filter")[0].complete_structured(next_action_request())
    other = await serve("unknown_finish")[0].complete_structured(next_action_request())
    assert other.stop_reason == "other"


@pytest.mark.tc("TC-P.18")
async def test_json_schema_mode_request_and_responses() -> None:
    a, tap = serve("json_schema_success")
    req = next_action_request()
    ok = await a.complete_structured(req)
    body = tap.json_bodies()[0]
    assert "tools" not in body and "tool_choice" not in body
    rf = body["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"] == {"name": "propose_action", "schema": req.output_schema.json_schema, "strict": True}
    assert body["temperature"] == 0
    assert ok.parsed == {"action": {"type": "read_snapshot"}} and ok.stop_reason == "tool_use"
    empty = await serve("json_schema_empty")[0].complete_structured(next_action_request())
    assert empty.parsed is None and empty.stop_reason == "end_turn"
    nonjson = await serve("json_schema_nonjson")[0].complete_structured(next_action_request())
    assert nonjson.parsed is None and nonjson.raw_text == "hello there" and nonjson.stop_reason == "other"
    assert validate_action(nonjson.parsed, ctx()).result == "invalid"


@pytest.mark.tc("TC-P.13")
async def test_extraction_request_uses_the_extract_params_function() -> None:
    a, tap = serve("extract_success")
    res = await a.complete_structured(extraction_request())
    body = tap.json_bodies()[0]
    assert body["tool_choice"] == {"type": "function", "function": {"name": "extract_params"}}
    assert body["tools"][0]["function"]["name"] == "extract_params"
    assert res.parsed == {"requested_scope": "customer", "customer": {"name": "Beta Heating"}}


@pytest.mark.tc("TC-P.21")
async def test_two_tool_calls_are_surfaced_as_multiple_actions() -> None:
    a, _ = serve("two_tool_calls")
    res = await a.complete_structured(next_action_request())
    assert res.parsed == {"action": [{"type": "read_snapshot"}, {"type": "click", "target": "s7e5"}]}
    verdict = validate_action(res.parsed, ctx())
    assert [e.code for e in verdict.errors] == ["multiple_actions"] and verdict.action is None


STATUS_TABLE: list[tuple[int, type[ProviderError], float | None, dict[str, str]]] = [
    (401, ProviderAuthError, None, {}),
    (403, ProviderAuthError, None, {}),
    (400, ProviderBadRequestError, None, {}),
    (404, ProviderBadRequestError, None, {}),
    (429, ProviderTransientError, 2.0, {"retry-after": "2"}),
    (429, ProviderTransientError, 60.0, {"retry-after": "60"}),
    (500, ProviderTransientError, None, {}),
    (502, ProviderTransientError, None, {}),
    (503, ProviderTransientError, None, {}),
    (529, ProviderTransientError, None, {}),
]


@pytest.mark.tc("TC-P.22")
@pytest.mark.parametrize("mode", ["tools", "json_schema"])
@pytest.mark.parametrize(("status", "err", "retry_after", "headers"), STATUS_TABLE)
async def test_http_errors_map_to_typed_errors_with_one_call(mode: str, status: int, err: type[ProviderError], retry_after: float | None, headers: dict[str, str]) -> None:
    a, tap = adapter(lambda _r: httpx.Response(status, json={"error": {"message": "m", "type": "t"}}, headers=headers), mode=mode)
    with pytest.raises(ProviderError) as exc:
        await a.complete_structured(next_action_request())
    assert type(exc.value) is err
    if isinstance(exc.value, ProviderTransientError):
        assert exc.value.retry_after_s == retry_after
    assert tap.calls == 1


@pytest.mark.tc("TC-P.22")
@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError])
async def test_timeout_and_connection_reset_are_transient(exc_type: type[Exception]) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise exc_type("boom", request=request)

    a, tap = adapter(boom)
    with pytest.raises(ProviderTransientError):
        await a.complete_structured(next_action_request())
    assert tap.calls == 1


@pytest.mark.tc("TC-P.23")
async def test_compatible_endpoint_variants_are_tolerated() -> None:
    a, _ = serve("compat_minimal")
    res = await a.complete_structured(next_action_request())
    assert res.usage is None
    assert res.provider_request_id is None
    assert res.parsed == {"action": {"type": "read_snapshot"}} and res.stop_reason == "tool_use"
    assert res.model_version == "local-llm"
    # no 'usage', no 'system_fingerprint', no 'id', unknown fields everywhere: still fine


@pytest.mark.tc("TC-P.23")
async def test_every_recorded_openai_fixture_replays() -> None:
    for name, doc in FIXTURES.items():
        a, _ = serve(name)
        req = extraction_request() if doc["purpose"] == "param_extraction" else next_action_request()
        if "expect_error" in doc:
            with pytest.raises(ProviderError) as exc:
                await a.complete_structured(req)
            assert type(exc.value).__name__ == doc["expect_error"], name
            continue
        got = (await a.complete_structured(req)).model_dump()
        for key in ("parsed", "raw_text", "stop_reason", "usage", "model_version", "provider_request_id"):
            assert got[key] == doc["expect"][key], (name, key)


# ---- G-18: temperature rejection is a typed BadRequest subtype carrying the provider minimum ------


def temp_error(message: str = "Unsupported value: 'temperature' does not support 0", metadata: dict[str, Any] | None = None) -> httpx.Response:
    err: dict[str, Any] = {"message": message, "type": "invalid_request_error", "param": "temperature", "code": "unsupported_value"}
    if metadata is not None:
        err["metadata"] = metadata
    return httpx.Response(400, json={"error": err})


@pytest.mark.tc("TC-P.22")
async def test_temperature_400_raises_the_subtype_without_minimum() -> None:
    a, tap = adapter(lambda _r: temp_error())
    with pytest.raises(ProviderTemperatureUnsupported) as exc:
        await a.complete_structured(next_action_request())
    assert isinstance(exc.value, ProviderBadRequestError)
    assert exc.value.min_temperature is None
    assert tap.calls == 1  # the adapter itself never re-issues


@pytest.mark.parametrize(
    ("message", "metadata", "expected"),
    [
        ("temperature must be at least 0.15", None, 0.15),
        ("Unsupported value: temperature minimum is 0.1", None, 0.1),
        ("temperature must be >= 0.2", None, 0.2),
        ("temperature unsupported", {"min_temperature": 0.05}, 0.05),
        ("temperature must be at least 1", None, 1.0),
        ("temperature unsupported", None, None),
    ],
)
async def test_temperature_minimum_is_read_from_message_or_metadata(message: str, metadata: dict[str, Any] | None, expected: float | None) -> None:
    a, _ = adapter(lambda _r: temp_error(message, metadata))
    with pytest.raises(ProviderTemperatureUnsupported) as exc:
        await a.complete_structured(next_action_request())
    assert exc.value.min_temperature == expected


async def test_other_400_stays_a_plain_bad_request() -> None:
    a, _ = adapter(lambda _r: httpx.Response(400, json={"error": {"message": "bad", "param": "messages"}}))
    with pytest.raises(ProviderBadRequestError) as exc:
        await a.complete_structured(next_action_request())
    assert not isinstance(exc.value, ProviderTemperatureUnsupported)


async def test_requested_temperature_is_sent_as_given() -> None:
    a, tap = serve("tools_success")
    await a.complete_structured(next_action_request(temperature=0.1))
    assert tap.json_bodies()[0]["temperature"] == 0.1
