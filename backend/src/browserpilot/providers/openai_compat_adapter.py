"""OpenAI-compatible Chat Completions adapter: ``tools`` (default) and ``json_schema`` modes.

``json_object`` mode is refused at registry startup (TC-P.19). Exactly one HTTP call per invocation.
G-18: an HTTP 400 whose ``error.param`` is ``temperature`` raises ``ProviderTemperatureUnsupported``
carrying the provider-reported minimum when the body states one; the gateway decides about the
single re-issue. ``content_filter`` is an explicit refusal; ``stop`` is ``end_turn``; unknown values
map to ``other``.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

import httpx2  # the SDK builds on httpx2, so the injected test transport must be an httpx2 client
import openai

from browserpilot.contracts.provider import ProviderName, StopReason
from browserpilot.providers.base import (
    ProviderRefusal,
    ProviderTemperatureUnsupported,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
    map_status_error,
    merge_tool_inputs,
    quiet_sdk_logging,
    usage_from,
)

StructuredMode = Literal["tools", "json_schema"]
STRUCTURED_MODES: tuple[str, ...] = ("tools", "json_schema")

_FINISH: dict[str, StopReason] = {
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "stop": "end_turn",
    "length": "length",
}
_MIN_RE = re.compile(
    r"(?i)(?:at least|minimum(?: value)?(?: is| of)?|min(?:imum)?[ _]temperature"
    r"(?: is| of)?|>=|≥)\s*:?\s*([0-9]+(?:\.[0-9]+)?)"
)


def _temperature_minimum(error: dict[str, Any]) -> float | None:
    meta = error.get("metadata")
    if isinstance(meta, dict):
        for key in ("min_temperature", "minimum_temperature", "minimum"):
            value = meta.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                return float(value)
    message = error.get("message")
    if isinstance(message, str) and (m := _MIN_RE.search(message)):
        return float(m.group(1))
    return None


class OpenAICompatAdapter:
    name: ProviderName = "openai_compatible"
    sdk_max_retries = 0

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        structured_mode: str = "tools",
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        if structured_mode not in STRUCTURED_MODES:
            raise ValueError(f"unsupported structured mode {structured_mode!r}")
        self._model = model
        self.structured_mode: StructuredMode = structured_mode  # type: ignore[assignment]
        self.http_client = http_client or httpx2.AsyncClient()
        # last_wire_request: exact body of the last HTTP call (wire-byte tests)
        self.last_wire_request: bytes | None = None
        quiet_sdk_logging("openai")
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            max_retries=self.sdk_max_retries,
            http_client=self.http_client,
        )

    def _request_kwargs(self, req: StructuredRequest) -> dict[str, Any]:
        name = req.output_schema.name
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": req.system},
                *({"role": m.role, "content": m.content} for m in req.messages),
            ],
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
            "timeout": float(req.timeout_s),
        }
        if self.structured_mode == "tools":
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {"name": name, "parameters": req.output_schema.json_schema},
                }
            ]
            kwargs["tool_choice"] = {"type": "function", "function": {"name": name}}
        else:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": name,
                    "schema": req.output_schema.json_schema,
                    "strict": True,
                },
            }
        return kwargs

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        started = time.monotonic()
        try:
            create = self._client.chat.completions.with_raw_response.create
            raw = await create(**self._request_kwargs(req))
        except openai.APIStatusError as exc:
            self._capture_wire(exc.response)
            headers = {k.lower(): v for k, v in exc.response.headers.items()}
            if exc.status_code == 400:
                error = self._error_object(exc.response)
                if error.get("param") == "temperature":
                    raise ProviderTemperatureUnsupported(
                        "the endpoint rejected the requested temperature",
                        min_temperature=_temperature_minimum(error),
                    ) from None
            raise map_status_error("openai-compatible", exc.status_code, headers) from None
        except openai.APITimeoutError:
            raise ProviderTransientError("openai-compatible request timed out") from None
        except openai.APIConnectionError:
            raise ProviderTransientError("openai-compatible connection error") from None
        latency_ms = int((time.monotonic() - started) * 1000)
        self._capture_wire(raw.http_response)
        # safety net: raw paths must never parse an error body
        if raw.http_response.status_code >= 300:
            raise map_status_error(
                "openai-compatible",
                raw.http_response.status_code,
                {k.lower(): v for k, v in raw.http_response.headers.items()},
            )
        try:
            data: Any = raw.http_response.json()
        except ValueError:
            raise ProviderTransientError("openai-compatible returned a non-JSON body") from None
        return self._parse(data, raw.headers.get("x-request-id"), latency_ms)

    def _capture_wire(self, response: Any) -> None:
        """Record the exact request bytes for the wire-byte tests (ST-12); never raises."""
        try:
            self.last_wire_request = response.request.content
        except Exception:  # noqa: BLE001, S110 - capture is best-effort, a test aid only
            pass

    @staticmethod
    def _error_object(response: httpx2.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError:
            return {}
        error = body.get("error") if isinstance(body, dict) else None
        return error if isinstance(error, dict) else {}

    def _parse(
        self, data: Any, header_request_id: str | None, latency_ms: int
    ) -> StructuredResponse:
        choices = data.get("choices") if isinstance(data, dict) else None
        has_choice = isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict)
        choice = choices[0] if has_choice else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        finish = choice.get("finish_reason")
        if finish == "content_filter":
            raise ProviderRefusal("the endpoint filtered the content")
        content = message.get("content")
        text = content if isinstance(content, str) else None
        stop: StopReason = _FINISH.get(finish, "other") if isinstance(finish, str) else "other"
        parsed: dict[str, Any] | None = None
        raw_text = text if text else None

        if self.structured_mode == "tools":
            inputs: list[Any] = []
            bad_args: str | None = None
            for call in message.get("tool_calls") or []:
                fn = call.get("function") if isinstance(call, dict) else None
                args = fn.get("arguments") if isinstance(fn, dict) else None
                try:
                    inputs.append(json.loads(args) if isinstance(args, str) else args)
                except ValueError:
                    bad_args = args if isinstance(args, str) else None
            parsed = merge_tool_inputs(inputs)
            if bad_args is not None and parsed is None:
                raw_text, stop = bad_args, "other"  # unparseable arguments: a counted invalid step
        elif text:
            try:
                obj = json.loads(text)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                parsed, raw_text = obj, None
                stop = "tool_use" if stop == "end_turn" else stop
            else:
                stop = "other"  # non-JSON content: a counted invalid step
        usage_obj = data.get("usage") if isinstance(data, dict) else None
        usage = usage_from(usage_obj, "prompt_tokens", "completion_tokens")
        version = data.get("model") if isinstance(data, dict) else None
        rid = header_request_id or (data.get("id") if isinstance(data, dict) else None)
        return StructuredResponse(
            parsed=parsed,
            raw_text=raw_text,
            usage=usage,
            model=self._model,
            model_version=version if isinstance(version, str) else None,
            stop_reason=stop,
            provider_request_id=rid if isinstance(rid, str) else None,
            latency_ms=latency_ms,
        )
