# ruff: noqa: E501
"""LLMGateway: the single path to a model provider (C3, architecture 9.1).

The only module outside ``browserpilot.providers`` that imports it. Retries live here (up to 3 transient
attempts; the backoff ladder is 1 s then 2 s, each delay multiplied by a uniform factor in [0.75, 1.25],
and a ``Retry-After`` from the provider is honoured unjittered, capped at 10 s — D-9/G-19). A temperature
rejection is re-issued once immediately at the provider-reported minimum (default 0.1, final bad request
above 0.2) and does not consume the transient budget (G-18). Adapters raise and never retry. It accepts
only a ``SanitizedContext`` (built by ``ContextBuilder``) and never raises provider errors: the outcome of
the call, error included, is returned so the caller records ``model_calls`` in its transaction. ``rng``,
``sleep`` and ``clock`` are injectable so the whole policy is testable without wall time (TC-P.27).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from browserpilot.contracts.provider import (
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderTemperatureUnsupported,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
)
from browserpilot.orchestrator.llm.context_builder import SanitizedContext
from browserpilot.orchestrator.llm.redactor import Redactor
from browserpilot.providers.registry import ProviderConfigError as ProviderConfigError
from browserpilot.providers.registry import UnknownProviderError as UnknownProviderError
from browserpilot.providers.registry import create_provider

MAX_ATTEMPTS = 3  # transient attempts per call, G-19
RETRY_AFTER_CAP_S = 10.0  # a Retry-After beyond this is waited only to the cap
TEMPERATURE_REISSUE_MAX = 0.2  # a provider minimum above this aborts the task (G-18)
TEMPERATURE_DEFAULT_REISSUE = 0.1  # used when the provider reports no minimum (G-18)


class _Rng(Protocol):
    def uniform(self, a: float, b: float) -> float: ...


@dataclass(frozen=True)
class GatewayCall:
    """Everything a caller needs to write the ``model_calls`` row and act on the result."""

    purpose: str
    provider: str
    model: str
    prompt_template_version: str
    temperature: float
    attempts: int
    latency_ms: int
    request_sha256: str
    request_redacted: dict[str, Any]
    response: StructuredResponse | None = None
    error: ProviderError | None = None
    response_sha256: str | None = None
    response_redacted: Any | None = None
    redaction_count: int = 0
    temperature_reissued: bool = False

    @property
    def error_class(self) -> str | None:
        return type(self.error).__name__ if self.error is not None else None

    @property
    def usage(self) -> dict[str, int] | None:
        if self.response is None or self.response.usage is None:
            return None
        return self.response.usage.model_dump()


class LLMGateway:
    def __init__(
        self,
        provider: ModelProvider,
        redactor: Redactor,
        *,
        model_label: str = "unknown",
        backoff_base_s: float = 1.0,
        rng: _Rng = random,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider = provider
        self._redactor = redactor
        self._model_label = model_label
        self._backoff = backoff_base_s
        self._rng = rng
        self._sleep = sleep
        self._clock = clock

    @classmethod
    def from_config(
        cls,
        provider_name: str,
        config: Mapping[str, Any],
        redactor: Redactor,
        *,
        model_label: str | None = None,
        backoff_base_s: float = 1.0,
    ) -> LLMGateway:
        provider = create_provider(provider_name, config)
        return cls(
            provider,
            redactor,
            model_label=model_label or provider_name,
            backoff_base_s=backoff_base_s,
        )

    @property
    def provider_name(self) -> str:
        return str(self._provider.name)

    @property
    def model_label(self) -> str:
        return self._model_label

    async def extract_params(self, ctx: SanitizedContext) -> GatewayCall:
        return await self._call(ctx)

    async def propose_action(self, ctx: SanitizedContext) -> GatewayCall:
        return await self._call(ctx)

    async def _call(self, ctx: SanitizedContext) -> GatewayCall:
        if not isinstance(ctx, SanitizedContext):
            raise TypeError("LLMGateway accepts only a SanitizedContext")
        req = ctx.request
        request_sha = hashlib.sha256(req.model_dump_json().encode()).hexdigest()
        request_redacted = {
            "system": req.system,
            "messages": [m.model_dump() for m in req.messages],
            "output_schema": req.output_schema.name,
        }
        started = self._clock()
        sent: StructuredRequest = req
        attempts = 0
        transient_tries = 0
        reissued = False
        error: ProviderError | None = None
        response: StructuredResponse | None = None
        while True:
            attempts += 1
            try:
                response = await self._provider.complete_structured(sent)
                error = None
                break
            except ProviderAuthError as exc:  # never retried
                error = exc
                break
            except ProviderTransientError as exc:
                error = exc
                transient_tries += 1
                if transient_tries >= MAX_ATTEMPTS:
                    break
                if exc.retry_after_s is not None:  # honoured exactly, unjittered, capped (G-19)
                    delay = min(exc.retry_after_s, RETRY_AFTER_CAP_S)
                else:
                    ladder = self._backoff * (2 ** (transient_tries - 1))
                    delay = ladder * self._rng.uniform(0.75, 1.25)  # noqa: S311
                await self._sleep(delay)
            except ProviderTemperatureUnsupported as exc:
                if reissued:  # only one re-issue is tried (G-18)
                    error = exc
                    break
                minimum = exc.min_temperature
                if minimum is not None and minimum > TEMPERATURE_REISSUE_MAX:
                    error = ProviderBadRequestError(
                        f"provider requires temperature >= {minimum}, above the {TEMPERATURE_REISSUE_MAX} limit"
                    )
                    break
                chosen = (
                    minimum
                    if minimum is not None and 0.0 < minimum <= TEMPERATURE_REISSUE_MAX
                    else TEMPERATURE_DEFAULT_REISSUE
                )
                sent = sent.model_copy(update={"temperature": chosen})
                reissued = True  # immediate re-issue, no sleep, not charged to the transient budget
            except ProviderError as exc:  # bad request, refusal: no retry
                error = exc
                break
        latency_ms = max(0, int((self._clock() - started) * 1000))

        response_sha: str | None = None
        response_redacted: Any | None = None
        if response is not None:
            body = {
                "parsed": response.parsed,
                "raw_text": response.raw_text,
                "stop": response.stop_reason,
            }
            response_sha = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
            response_redacted, _ = self._redactor.redact_json(body)
        return GatewayCall(
            purpose=req.purpose,
            provider=str(self._provider.name),
            model=response.model if response is not None else self._model_label,
            prompt_template_version=req.prompt_template_version,
            temperature=float(sent.temperature),
            attempts=attempts,
            latency_ms=latency_ms,
            request_sha256=request_sha,
            request_redacted=request_redacted,
            response=response,
            error=error,
            response_sha256=response_sha,
            response_redacted=response_redacted,
            redaction_count=ctx.redaction_count,
            temperature_reissued=reissued,
        )
