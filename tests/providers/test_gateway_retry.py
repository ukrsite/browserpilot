# ruff: noqa: E501
"""TC-11.8, TC-11.9, TC-P.27 (G-19 jitter and Retry-After) and G-18 (temperature re-issue)."""

from __future__ import annotations

import random
from collections.abc import Callable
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
    StructuredRequest,
    StructuredResponse,
    Usage,
)
from browserpilot.orchestrator.llm.context_builder import ContextBuilder, SanitizedContext
from browserpilot.orchestrator.llm.gateway import GatewayCall, LLMGateway
from browserpilot.orchestrator.llm.redactor import Redactor
from browserpilot.providers.anthropic_adapter import AnthropicAdapter

from tests.fixtures.plugins.capturing import response_from_fixture, tapped_client

pytestmark = pytest.mark.unit

OK = StructuredResponse(parsed={"action": {"type": "read_snapshot"}}, usage=Usage(input_tokens=1, output_tokens=2), model="m", stop_reason="tool_use")


class Seq:
    """Provider that plays a fixed sequence of outcomes (exceptions are raised) and records requests."""

    name = "scripted"

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[StructuredRequest] = []

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        self.requests.append(req)
        out = self.outcomes.pop(0) if self.outcomes else OK
        if isinstance(out, BaseException):
            raise out
        assert isinstance(out, StructuredResponse)
        return out


class Clock:
    def __init__(self) -> None:
        self.sleeps: list[float] = []
        self.now = 1000.0

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s

    def __call__(self) -> float:
        return self.now


def ctx() -> SanitizedContext:
    return ContextBuilder(Redactor()).build_param_extraction("Create customer Beta Heating")


def gw(provider: Any, clock: Clock, seed: int = 1) -> LLMGateway:
    return LLMGateway(provider, Redactor(), rng=random.Random(seed), sleep=clock.sleep, clock=clock)


def transient(ra: float | None = None) -> ProviderTransientError:
    return ProviderTransientError("t", retry_after_s=ra)


# ---------------------------------------------------------------- TC-P.27: fake-clock matrix


@pytest.mark.tc("TC-P.27")
@pytest.mark.parametrize("failures", [1, 2])
async def test_transient_then_success_attempts_and_backoff(failures: int) -> None:
    clock, p = Clock(), Seq(*[transient() for _ in range(failures)], OK)
    call = await gw(p, clock).extract_params(ctx())
    assert call.error is None and call.response == OK
    assert call.attempts == failures + 1
    assert len(clock.sleeps) == failures
    base = [1.0, 2.0]
    for i, s in enumerate(clock.sleeps):
        assert 0.75 * base[i] <= s <= 1.25 * base[i], (i, s)


@pytest.mark.tc("TC-P.27")
async def test_three_transient_failures_exhaust_after_three_attempts() -> None:
    clock, p = Clock(), Seq(transient(), transient(), transient(), OK)
    call = await gw(p, clock).extract_params(ctx())
    assert call.attempts == 3 and len(p.requests) == 3  # the 4th scripted outcome is never reached
    assert isinstance(call.error, ProviderTransientError) and call.response is None
    assert len(clock.sleeps) == 2  # nothing sleeps after the last attempt


@pytest.mark.tc("TC-P.27")
@pytest.mark.parametrize("err", [ProviderAuthError("a"), ProviderBadRequestError("b"), ProviderRefusal("r")])
async def test_auth_bad_request_and_refusal_are_never_retried(err: ProviderError) -> None:
    clock, p = Clock(), Seq(err, OK)
    call = await gw(p, clock).extract_params(ctx())
    assert call.attempts == 1 and len(p.requests) == 1 and clock.sleeps == []
    assert call.error is err


@pytest.mark.tc("TC-P.27")
async def test_retry_after_two_then_sixty_is_honoured_unjittered_and_capped() -> None:
    clock, p = Clock(), Seq(transient(2), transient(60), transient(60))
    call = await gw(p, clock).extract_params(ctx())
    assert clock.sleeps == [2.0, 10.0]  # exact: no jitter on Retry-After, 60 capped at 10
    assert call.attempts == 3 and isinstance(call.error, ProviderTransientError)


@pytest.mark.tc("TC-P.27")
async def test_retry_after_smaller_than_backoff_is_still_what_the_server_asked() -> None:
    clock, p = Clock(), Seq(transient(0.25), OK)
    await gw(p, clock).extract_params(ctx())
    assert clock.sleeps == [0.25]


@pytest.mark.tc("TC-P.27")
async def test_jitter_is_uniform_within_bounds_seeded_and_actually_varies() -> None:
    first: list[float] = []
    second: list[float] = []
    for seed in range(200):
        clock, p = Clock(), Seq(transient(), transient(), transient())
        await gw(p, clock, seed).extract_params(ctx())
        first.append(clock.sleeps[0])
        second.append(clock.sleeps[1])
    assert all(0.75 <= s <= 1.25 for s in first)
    assert all(1.5 <= s <= 2.5 for s in second)
    assert len({round(s, 6) for s in first}) > 50  # jitter present
    assert min(first) < 0.8 and max(first) > 1.2  # spans the interval, not a constant factor
    # injectable seeded RNG: identical seed gives identical sleeps
    c1, c2 = Clock(), Clock()
    await gw(Seq(transient(), transient(), transient()), c1, 7).extract_params(ctx())
    await gw(Seq(transient(), transient(), transient()), c2, 7).extract_params(ctx())
    assert c1.sleeps == c2.sleeps


@pytest.mark.tc("TC-P.27")
async def test_latency_uses_the_injected_clock() -> None:
    clock, p = Clock(), Seq(transient(2), OK)
    call = await gw(p, clock).extract_params(ctx())
    assert call.latency_ms == 2000


# ---------------------------------------------------------------- TC-11.8 / 11.9 through the real adapter


def anthropic_over(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[AnthropicAdapter, Any]:
    client, tap = tapped_client(handler)
    return AnthropicAdapter(api_key="k", model="test-model", base_url="http://wire.test", http_client=client), tap


def ok_response() -> httpx.Response:
    from tests.fixtures.plugins.capturing import load_fixtures

    doc = next(f for f in load_fixtures("anthropic") if f["name"] == "extract_params_success")
    return response_from_fixture(doc)


@pytest.mark.tc("TC-11.8")
async def test_429_retry_after_two_then_sixty_via_adapter_fails_after_three_attempts() -> None:
    seq = [("2", 429), ("60", 429), ("60", 429)]

    def handler(_r: httpx.Request) -> httpx.Response:
        ra, status = seq.pop(0)
        return httpx.Response(status, json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}}, headers={"retry-after": ra})

    adapter, tap = anthropic_over(handler)
    clock = Clock()
    call = await gw(adapter, clock).extract_params(ctx())
    assert clock.sleeps == [2.0, 10.0]
    assert tap.calls == 3 and call.attempts == 3
    assert isinstance(call.error, ProviderTransientError) and call.response is None


@pytest.mark.tc("TC-11.9")
@pytest.mark.parametrize("statuses", [[500], [502], [503], [500, 502], [503, 502]])
async def test_5xx_sequences_use_the_same_policy_and_continue_on_success(statuses: list[int]) -> None:
    queue = list(statuses)

    def handler(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(queue.pop(0), json={"type": "error", "error": {"type": "api_error", "message": "x"}}) if queue else ok_response()

    adapter, tap = anthropic_over(handler)
    clock = Clock()
    call = await gw(adapter, clock).extract_params(ctx())
    assert call.error is None and call.response is not None and call.response.parsed is not None
    assert call.attempts == len(statuses) + 1 == tap.calls
    assert len(clock.sleeps) == len(statuses)
    for i, s in enumerate(clock.sleeps):
        assert 0.75 * (1 << i) <= s <= 1.25 * (1 << i)


@pytest.mark.tc("TC-11.9")
async def test_500_502_503_all_three_fail_after_three_attempts() -> None:
    queue = [500, 502, 503]
    adapter, tap = anthropic_over(lambda _r: httpx.Response(queue.pop(0), json={}))
    call = await gw(adapter, Clock()).extract_params(ctx())
    assert tap.calls == 3 and isinstance(call.error, ProviderTransientError)


# ---------------------------------------------------------------- G-18: temperature fallback


def temp_unsupported(minimum: float | None) -> ProviderTemperatureUnsupported:
    return ProviderTemperatureUnsupported("temperature unsupported", min_temperature=minimum)


async def test_g18_reissue_once_with_default_point_one() -> None:
    clock, p = Clock(), Seq(temp_unsupported(None), OK)
    call = await gw(p, clock).extract_params(ctx())
    assert call.error is None and call.response == OK
    assert [r.temperature for r in p.requests] == [0, 0.1]
    assert call.temperature == 0.1 and call.temperature_reissued is True
    assert clock.sleeps == []  # a re-issue is immediate


async def test_g18_reissue_uses_the_provider_reported_minimum() -> None:
    p = Seq(temp_unsupported(0.15), OK)
    call = await gw(p, Clock()).extract_params(ctx())
    assert [r.temperature for r in p.requests] == [0, 0.15] and call.temperature == 0.15


async def test_g18_minimum_of_exactly_point_two_is_allowed() -> None:
    p = Seq(temp_unsupported(0.2), OK)
    call = await gw(p, Clock()).extract_params(ctx())
    assert call.temperature == 0.2 and call.error is None


async def test_g18_minimum_above_point_two_is_a_final_bad_request() -> None:
    p = Seq(temp_unsupported(1.0), OK)
    call = await gw(p, Clock()).extract_params(ctx())
    assert len(p.requests) == 1
    assert isinstance(call.error, ProviderBadRequestError) and call.response is None
    assert call.temperature == 0  # nothing else was sent


async def test_g18_only_one_reissue() -> None:
    p = Seq(temp_unsupported(None), temp_unsupported(0.1), OK)
    call = await gw(p, Clock()).extract_params(ctx())
    assert len(p.requests) == 2
    assert isinstance(call.error, ProviderBadRequestError)
    assert call.temperature == 0.1


async def test_g18_reissue_does_not_consume_the_transient_budget() -> None:
    p = Seq(temp_unsupported(None), transient(), transient(), OK)
    call = await gw(p, Clock()).extract_params(ctx())
    assert call.error is None and len(p.requests) == 4
    assert [r.temperature for r in p.requests] == [0, 0.1, 0.1, 0.1]
    p2 = Seq(temp_unsupported(None), transient(), transient(), transient(), OK)
    call2 = await gw(p2, Clock()).extract_params(ctx())
    assert isinstance(call2.error, ProviderTransientError) and len(p2.requests) == 4


async def test_unit_part_of_tc_11_17_11_18_missing_usage_and_bounded_attempts() -> None:
    """Untagged here: the stored-row halves of TC-11.17 and TC-11.18 belong to S7a (D-11)."""
    no_usage = StructuredResponse(parsed={"a": 1}, usage=None, model="m", stop_reason="tool_use")
    call = await gw(Seq(no_usage), Clock()).extract_params(ctx())
    assert call.usage is None and call.attempts == 1
    p = Seq(*[transient() for _ in range(10)])
    call2 = await gw(p, Clock()).extract_params(ctx())
    assert call2.attempts == 3 and len(p.requests) == 3
    assert call2.prompt_template_version == "v1" and call2.temperature == 0 and call2.model


async def test_gateway_accepts_only_a_sanitized_context() -> None:
    g = gw(Seq(OK), Clock())
    with pytest.raises(TypeError):
        await g.extract_params(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        await g.propose_action(StructuredRequest.model_validate({"purpose": "next_action", "system": "s", "messages": [], "output_schema": {"name": "propose_action", "json_schema": {}}}))  # type: ignore[arg-type]


def test_gatewaycall_error_class_property() -> None:
    c = GatewayCall(purpose="p", provider="x", model="m", prompt_template_version="v1", temperature=0, attempts=1, latency_ms=0, request_sha256="0" * 64, request_redacted={}, error=ProviderAuthError("x"))
    assert c.error_class == "ProviderAuthError"
