# ruff: noqa: E501
"""Wire-mock HTTP server (G-24): real adapters against a scripted engine, over the wire, in-process.

``WireServer(engine)`` answers ``/v1/messages`` (Anthropic shape) and ``/v1/chat/completions`` (OpenAI
shape, ``tools`` and ``json_schema`` request formats) through an ``httpx2`` MockTransport — no sockets,
no CI network. The body drives the same ``ScriptedProvider`` engine the scripted-only tests use, so
conformance assertions are identical across all four provider kinds. Provider errors map to HTTP
statuses (transient 503, auth 401, bad request 400); a refusal is a 200 with the format's refusal
marker. ``requests`` records every parsed body, exactly as the adapter sent it.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
from browserpilot.contracts.provider import (
    Message,
    OutputSchema,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRefusal,
    ProviderTransientError,
    StructuredRequest,
)
from browserpilot.providers.fake import ScriptedProvider

ANTHROPIC_FAULTS = {
    ProviderTransientError: (503, "overloaded_error"),
    ProviderAuthError: (401, "authentication_error"),
    ProviderBadRequestError: (400, "invalid_request_error"),
}
OPENAI_FAULTS = {
    ProviderTransientError: (503, "server_error"),
    ProviderAuthError: (401, "authentication_error"),
    ProviderBadRequestError: (400, "invalid_request_error"),
}


class WireServer:
    def __init__(self, engine: ScriptedProvider) -> None:
        self.engine = engine
        self.requests: list[dict[str, Any]] = []

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(self._handle), base_url="http://wire.test"
        )

    async def _handle(self, request: httpx2.Request) -> httpx2.Response:
        body: Any = json.loads(request.content or b"{}")
        if not isinstance(body, dict):
            body = {}
        self.requests.append(body)
        path = request.url.path
        if path == "/v1/messages":
            return await self._anthropic(body)
        if path == "/v1/chat/completions":
            return await self._openai(body)
        return httpx2.Response(404, json={"error": "not found"})

    # ---------------------------------------------------------------- request -> engine

    @staticmethod
    def _to_request(body: dict[str, Any], *, anthropic: bool) -> tuple[StructuredRequest, str]:
        """Rebuild the contract the adapter sent; ``mode`` names the OpenAI response format."""
        mode = "tools"
        if anthropic:
            system = str(body.get("system", ""))
            messages = [
                Message(role=m.get("role", "user"), content=str(m.get("content", "")))
                for m in body.get("messages", [])
            ]
            tools = body.get("tools") or [{}]
            name = str(tools[0].get("name", "propose_action"))
        else:
            msgs = body.get("messages", [])
            system = " ".join(
                str(m.get("content", "")) for m in msgs if m.get("role") == "system"
            )
            messages = [
                Message(role=m.get("role", "user"), content=str(m.get("content", "")))
                for m in msgs
                if m.get("role") != "system"
            ]
            fmt = body.get("response_format")
            if isinstance(fmt, dict) and fmt.get("type") == "json_schema":
                mode = "json_schema"
                name = str((fmt.get("json_schema") or {}).get("name", "propose_action"))
            else:
                tools = body.get("tools") or [{}]
                name = str(((tools[0].get("function") or {})).get("name", "propose_action"))
        req = StructuredRequest(
            purpose="param_extraction" if name == "extract_params" else "next_action",
            system=system,
            prompt_template_version=str(body.get("prompt_template_version", "v1")),
            messages=messages,
            output_schema=OutputSchema(name=name, json_schema={}),
            temperature=float(body.get("temperature", 0)),
            max_output_tokens=int(body.get("max_tokens", 1024)),
        )
        return req, mode

    async def _respond(self, req: StructuredRequest) -> Any:
        """Run the engine; typed errors become (status, kind) fault tuples for the caller."""
        try:
            return ("ok", await self.engine.complete_structured(req))
        except (ProviderTransientError, ProviderAuthError, ProviderBadRequestError) as exc:
            return ("fault", exc)
        except ProviderRefusal as exc:
            return ("refusal", exc)

    # ---------------------------------------------------------------- format serializers

    async def _anthropic(self, body: dict[str, Any]) -> httpx2.Response:
        req, _ = self._to_request(body, anthropic=True)
        kind, payload = await self._respond(req)
        model = str(body.get("model", "wire-mock"))
        if kind == "fault":
            status, etype = next(
                (s, t) for e, (s, t) in ANTHROPIC_FAULTS.items() if isinstance(payload, e)
            )
            return httpx2.Response(
                status,
                json={"type": "error", "error": {"type": etype, "message": str(payload)}},
                headers={"retry-after": str(payload.retry_after_s)}
                if isinstance(payload, ProviderTransientError) and payload.retry_after_s is not None
                else {},
            )
        if kind == "refusal":
            content: list[dict[str, Any]] = [{"type": "refusal", "refusal": str(payload)}]
            stop, usage = "refusal", {"input_tokens": 1, "output_tokens": 0}
            return httpx2.Response(
                200,
                json={
                    "id": "msg_wire",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": content,
                    "stop_reason": stop,
                    "usage": usage,
                },
            )
        res = payload
        blocks: list[dict[str, Any]] = []
        if isinstance(res.parsed, dict):
            action = res.parsed.get("action")
            inputs = (
                [{"action": a} for a in action]
                if isinstance(action, list)
                else [res.parsed]
            )
            blocks = [
                {
                    "type": "tool_use",
                    "id": f"toolu_wire{i + 1}",
                    "name": req.output_schema.name,
                    "input": inp,
                }
                for i, inp in enumerate(inputs)
            ]
            stop = "tool_use"
        elif res.raw_text is not None:
            blocks = [{"type": "text", "text": res.raw_text}]
            stop = "stop_sequence"  # an unknown stop reason -> mapped to ``other`` by the adapter
        else:
            stop = "end_turn"
        usage = res.usage.model_dump() if res.usage else {"input_tokens": 1, "output_tokens": 1}
        return httpx2.Response(
            200,
            json={
                "id": "msg_wire",
                "type": "message",
                "role": "assistant",
                "model": res.model_version or model,
                "content": blocks,
                "stop_reason": stop,
                "usage": usage,
            },
            headers={"request-id": "msg_wire"},
        )

    async def _openai(self, body: dict[str, Any]) -> httpx2.Response:
        req, mode = self._to_request(body, anthropic=False)
        kind, payload = await self._respond(req)
        model = str(body.get("model", "wire-mock"))
        if kind == "fault":
            status, etype = next(
                (s, t) for e, (s, t) in OPENAI_FAULTS.items() if isinstance(payload, e)
            )
            return httpx2.Response(
                status,
                json={
                    "error": {
                        "message": str(payload),
                        "type": etype,
                        "param": None,
                        "code": None,
                    }
                },
                headers={"retry-after": str(payload.retry_after_s)}
                if isinstance(payload, ProviderTransientError) and payload.retry_after_s is not None
                else {},
            )
        if kind == "refusal":
            finish, message = "content_filter", {"role": "assistant", "content": None}
            usage = {"prompt_tokens": 1, "completion_tokens": 0}
            return self._openai_doc(model, finish, message, usage)
        res = payload
        message: dict[str, Any]
        if mode == "json_schema":
            message = {"role": "assistant", "content": json.dumps(res.parsed) if isinstance(res.parsed, dict) else res.raw_text}
            finish = "stop" if message["content"] is not None else "stop"
            if message["content"] is None and res.raw_text is None:
                finish = "stop"
        else:
            calls: list[dict[str, Any]] = []
            if isinstance(res.parsed, dict):
                action = res.parsed.get("action")
                inputs = (
                    [{"action": a} for a in action]
                    if isinstance(action, list)
                    else [res.parsed]
                )
                calls = [
                    {
                        "id": f"call_wire{i + 1}",
                        "type": "function",
                        "function": {
                            "name": req.output_schema.name,
                            "arguments": json.dumps(inp),
                        },
                    }
                    for i, inp in enumerate(inputs)
                ]
            message = {"role": "assistant", "content": res.raw_text}
            if calls:
                message["tool_calls"] = calls
                finish = "tool_calls"
            elif res.raw_text is not None:
                finish = "server_error"  # unstructured text -> mapped to ``other``
            else:
                finish = "stop"
        usage = (
            {"prompt_tokens": res.usage.input_tokens, "completion_tokens": res.usage.output_tokens}
            if res.usage
            else {"prompt_tokens": 1, "completion_tokens": 1}
        )
        return self._openai_doc(res.model_version or model, finish, message, usage)

    @staticmethod
    def _openai_doc(
        model: str, finish: str, message: dict[str, Any], usage: dict[str, int]
    ) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-wire",
                "object": "chat.completion",
                "model": model,
                "choices": [
                    {"index": 0, "message": message, "finish_reason": finish, "logprobs": None}
                ],
                "usage": usage,
            },
            headers={"x-request-id": "chatcmpl-wire"},
        )
