# ruff: noqa: E501
"""LLMGateway: the single path to a model provider (C3, architecture 9.1).

The only module outside ``browserpilot.providers`` that imports it. Retries live here (up to 3 attempts,
1 s then 2 s backoff with jitter, ``Retry-After`` honoured up to 10 s); adapters raise and never retry.
It accepts only a ``SanitizedContext`` (built by ``ContextBuilder``) and never raises provider errors: the
outcome of the call, error included, is returned so the caller records ``model_calls`` in its transaction.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from browserpilot.contracts.provider import (
    ModelProvider,
    ProviderAuthError,
    ProviderError,
    ProviderTransientError,
    StructuredResponse,
)
from browserpilot.orchestrator.llm.context_builder import SanitizedContext
from browserpilot.orchestrator.llm.redactor import Redactor
from browserpilot.providers.registry import create_provider

MAX_ATTEMPTS = 3
RETRY_AFTER_CAP_S = 10.0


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
    ) -> None:
        self._provider = provider
        self._redactor = redactor
        self._model_label = model_label
        self._backoff = backoff_base_s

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
        started = time.monotonic()
        error: ProviderError | None = None
        response: StructuredResponse | None = None
        attempts = 0
        while attempts < MAX_ATTEMPTS:
            attempts += 1
            try:
                response = await self._provider.complete_structured(req)
                error = None
                break
            except ProviderAuthError as exc:  # never retried
                error = exc
                break
            except ProviderTransientError as exc:
                error = exc
                if attempts >= MAX_ATTEMPTS:
                    break
                delay = self._backoff * (2 ** (attempts - 1)) * (1 + random.random() * 0.25)  # noqa: S311
                if exc.retry_after_s is not None:
                    delay = min(max(delay, exc.retry_after_s), RETRY_AFTER_CAP_S)
                await asyncio.sleep(delay)
            except ProviderError as exc:  # bad request, refusal: no retry
                error = exc
                break
        latency_ms = int((time.monotonic() - started) * 1000)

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
            temperature=float(req.temperature),
            attempts=attempts,
            latency_ms=latency_ms,
            request_sha256=request_sha,
            request_redacted=request_redacted,
            response=response,
            error=error,
            response_sha256=response_sha,
            response_redacted=response_redacted,
            redaction_count=ctx.redaction_count,
        )
