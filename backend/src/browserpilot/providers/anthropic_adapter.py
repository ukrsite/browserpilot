"""Anthropic Messages adapter: a forced tool call (architecture 9.2).

Exactly one HTTP call per invocation (``max_retries=0``); typed errors; text-only content blocks.
The response is read from the raw HTTP body so a forward-compatible or partial body never trips
SDK model construction. G-17: ``stop_reason == "refusal"`` (or a refusal content block) raises
``ProviderRefusal``; every other unknown stop reason maps to ``other``.
"""

from __future__ import annotations

import time
from typing import Any

import anthropic
import httpx2  # the SDK builds on httpx2, so the injected test transport must be an httpx2 client

from browserpilot.contracts.provider import ProviderName, StopReason
from browserpilot.providers.base import (
    ProviderRefusal,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
    map_status_error,
    merge_tool_inputs,
    quiet_sdk_logging,
    usage_from,
)

_STOP: dict[str, StopReason] = {
    "tool_use": "tool_use",
    "end_turn": "end_turn",
    "max_tokens": "length",
}


class AnthropicAdapter:
    name: ProviderName = "anthropic"
    sdk_max_retries = 0

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self._model = model
        self.http_client = http_client or httpx2.AsyncClient()
        # last_wire_request: exact body of the last HTTP call (wire-byte tests)
        self.last_wire_request: bytes | None = None
        quiet_sdk_logging("anthropic")
        # SDK 2.x authenticates a static key as ``Authorization: Bearer``; the Messages API
        # contract is ``x-api-key``. Force the documented header and drop the bearer line so the
        # key crosses on exactly one header, never in the body (TC-P.9).
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            max_retries=self.sdk_max_retries,
            http_client=self.http_client,
            default_headers={"X-Api-Key": api_key, "Authorization": anthropic.omit},
        )

    def _capture_wire(self, response: Any) -> None:
        """Record the exact request bytes for the wire-byte tests (ST-12); never raises."""
        try:
            self.last_wire_request = response.request.content
        except Exception:  # noqa: BLE001, S110 - capture is best-effort, a test aid only
            pass

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        tool = req.output_schema.name
        started = time.monotonic()
        try:
            raw = await self._client.messages.with_raw_response.create(
                model=self._model,
                max_tokens=req.max_output_tokens,
                # the 2.x client has no named ``temperature`` parameter; the field
                # still goes on the wire
                extra_body={"temperature": float(req.temperature)},
                system=req.system,
                messages=[{"role": m.role, "content": m.content} for m in req.messages],
                tools=[{"name": tool, "input_schema": req.output_schema.json_schema}],
                tool_choice={"type": "tool", "name": tool},
                timeout=float(req.timeout_s),
            )
        except anthropic.APIStatusError as exc:
            self._capture_wire(exc.response)
            headers = {k.lower(): v for k, v in exc.response.headers.items()}
            raise map_status_error("anthropic", exc.status_code, headers) from None
        except anthropic.APITimeoutError:
            raise ProviderTransientError("anthropic request timed out") from None
        except anthropic.APIConnectionError:
            raise ProviderTransientError("anthropic connection error") from None
        latency_ms = int((time.monotonic() - started) * 1000)
        self._capture_wire(raw.http_response)
        # safety net: raw paths must never parse an error body
        if raw.http_response.status_code >= 300:
            raise map_status_error(
                "anthropic",
                raw.http_response.status_code,
                {k.lower(): v for k, v in raw.http_response.headers.items()},
            )
        try:
            data: Any = raw.http_response.json()
        except ValueError:
            raise ProviderTransientError("anthropic returned a non-JSON body") from None
        if not isinstance(data, dict):
            raise ProviderTransientError("anthropic returned an unexpected body")

        blocks = [b for b in (data.get("content") or []) if isinstance(b, dict)]
        stop = data.get("stop_reason")
        if stop == "refusal" or any(b.get("type") == "refusal" for b in blocks):
            raise ProviderRefusal("the model refused the request")
        inputs = [b.get("input") for b in blocks if b.get("type") == "tool_use"]
        texts = [str(b.get("text", "")) for b in blocks if b.get("type") == "text"]
        version = data.get("model")
        request_id = raw.headers.get("request-id") or data.get("id")
        return StructuredResponse(
            parsed=merge_tool_inputs(inputs),
            raw_text="".join(texts) if texts else None,
            usage=usage_from(data.get("usage"), "input_tokens", "output_tokens"),
            model=self._model,
            model_version=version if isinstance(version, str) else None,
            stop_reason=_STOP.get(stop, "other") if isinstance(stop, str) else "other",
            provider_request_id=request_id if isinstance(request_id, str) else None,
            latency_ms=latency_ms,
        )
