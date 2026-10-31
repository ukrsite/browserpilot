# ruff: noqa: E501
"""Registry startup validation (unit part of TC-P.19, untagged: its owner is S7a) and the wire-mock server."""

from __future__ import annotations

import json
from typing import Any

import httpx2 as httpx
import pytest
from browserpilot.orchestrator.settings import OrchestratorSettings
from browserpilot.providers import registry
from browserpilot.providers.anthropic_adapter import AnthropicAdapter
from browserpilot.providers.fake import ScriptedProvider
from browserpilot.providers.openai_compat_adapter import OpenAICompatAdapter

from tests.fixtures.wire_server.app import WireServer

pytestmark = pytest.mark.con


def test_registry_lists_the_three_providers() -> None:
    assert registry.supported() == ["anthropic", "openai_compatible", "scripted"]


def test_anthropic_factory_requires_key_and_model() -> None:
    p = registry.create_provider("anthropic", {"anthropic_api_key": "k", "model": "m", "anthropic_base_url": "http://x"})
    assert isinstance(p, AnthropicAdapter) and p.name == "anthropic"
    with pytest.raises(registry.ProviderConfigError):
        registry.create_provider("anthropic", {"anthropic_api_key": None, "model": "m"})
    with pytest.raises(registry.ProviderConfigError):
        registry.create_provider("anthropic", {"anthropic_api_key": "k", "model": None})


def test_openai_factory_requires_base_url_key_and_model() -> None:
    cfg = {"openai_api_key": "k", "model": "m", "openai_base_url": "http://x/v1"}
    p = registry.create_provider("openai_compatible", cfg)
    assert isinstance(p, OpenAICompatAdapter) and p.name == "openai_compatible" and p.structured_mode == "tools"
    for drop in ("openai_api_key", "model", "openai_base_url"):
        with pytest.raises(registry.ProviderConfigError):
            registry.create_provider("openai_compatible", {**cfg, drop: None})


def test_json_object_mode_is_refused_at_registry_startup() -> None:
    cfg = {"openai_api_key": "k", "model": "m", "openai_base_url": "http://x/v1"}
    with pytest.raises(registry.ProviderConfigError, match="json_object"):
        registry.create_provider("openai_compatible", {**cfg, "openai_structured_mode": "json_object"})
    with pytest.raises(registry.ProviderConfigError):
        registry.create_provider("openai_compatible", {**cfg, "openai_structured_mode": "nonsense"})
    ok = registry.create_provider("openai_compatible", {**cfg, "openai_structured_mode": "json_schema"})
    assert isinstance(ok, OpenAICompatAdapter) and ok.structured_mode == "json_schema"


def test_unknown_provider_and_scripted_still_work() -> None:
    with pytest.raises(registry.UnknownProviderError):
        registry.create_provider("nope")
    with pytest.raises(ValueError):
        registry.create_provider("scripted", {})


def test_settings_read_the_new_provider_env_vars() -> None:
    s = OrchestratorSettings.from_env(
        {
            "BP_ORCH_DATABASE_URL": "postgresql+asyncpg://x",
            "BP_ORCH_PROVIDER": "anthropic",
            "BP_ORCH_ANTHROPIC_BASE_URL": "http://wire-mock:8090",
            "BP_ORCH_OPENAI_BASE_URL": "http://wire-mock:8090/v1",
            "BP_ORCH_OPENAI_STRUCTURED_MODE": "json_schema",
            "BP_ORCH_MODEL": "m",
            "BP_ORCH_ANTHROPIC_API_KEY": "secret-anthropic",
        }
    )
    cfg = s.provider_config
    assert cfg["anthropic_base_url"] == "http://wire-mock:8090"
    assert cfg["openai_base_url"] == "http://wire-mock:8090/v1"
    assert cfg["openai_structured_mode"] == "json_schema"
    assert cfg["model"] == "m"
    assert "secret-anthropic" not in repr(s)  # SecretStr
    defaults = OrchestratorSettings.from_env({"BP_ORCH_DATABASE_URL": "x"})
    assert defaults.anthropic_base_url is None and defaults.openai_structured_mode == "tools"


# ---------------------------------------------------------------- wire-mock server (G-24), in-process


async def post(client: httpx.AsyncClient, path: str, body: dict[str, Any]) -> httpx.Response:
    return await client.post(path, json=body)


async def test_wire_server_serves_the_anthropic_messages_format() -> None:
    server = WireServer(ScriptedProvider.from_dict({"name": "w", "steps": [{"emit": {"type": "read_snapshot"}}]}))
    body = {"model": "m", "max_tokens": 10, "temperature": 0, "system": "s", "messages": [{"role": "user", "content": "hi"}], "tools": [{"name": "propose_action", "input_schema": {"type": "object"}}], "tool_choice": {"type": "tool", "name": "propose_action"}}
    r = await post(server.client(), "/v1/messages", body)
    doc = r.json()
    assert r.status_code == 200 and doc["type"] == "message" and doc["stop_reason"] == "tool_use"
    assert doc["content"][0]["type"] == "tool_use" and doc["content"][0]["input"] == {"action": {"type": "read_snapshot"}}
    assert doc["usage"]["input_tokens"] >= 0
    assert server.requests == [body]


async def test_wire_server_serves_the_openai_chat_completions_format() -> None:
    server = WireServer(ScriptedProvider.from_dict({"name": "w", "steps": [{"emit": {"type": "read_snapshot"}}]}))
    body = {"model": "m", "temperature": 0, "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], "tools": [{"type": "function", "function": {"name": "propose_action", "parameters": {"type": "object"}}}], "tool_choice": {"type": "function", "function": {"name": "propose_action"}}}
    r = await post(server.client(), "/v1/chat/completions", body)
    doc = r.json()
    choice = doc["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {"action": {"type": "read_snapshot"}}
    assert doc["usage"]["prompt_tokens"] >= 0


async def test_wire_server_maps_faults_to_http_statuses() -> None:
    for name, status in [("ProviderTransientError", 503), ("ProviderAuthError", 401), ("ProviderBadRequestError", 400)]:
        server = WireServer(ScriptedProvider.from_dict({"name": "w", "faults": [{"at_call": 1, "raise": name}]}))
        r = await post(server.client(), "/v1/messages", {"model": "m", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}], "tools": [{"name": "propose_action", "input_schema": {}}], "tool_choice": {"type": "tool", "name": "propose_action"}})
        assert r.status_code == status, name


async def test_wire_server_unknown_route_is_404() -> None:
    server = WireServer(ScriptedProvider.from_dict({"name": "w"}))
    assert (await server.client().post("/nope", json={})).status_code == 404
