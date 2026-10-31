"""Provider registry: name -> factory, config-only selection (FR-8).

Startup validation lives here: a provider whose required settings are missing, or an endpoint
mode the MVP refuses (TC-P.19: ``json_object`` sends unstructured JSON), fails with
``ProviderConfigError`` at process start — never as a mid-task crash.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from browserpilot.providers.anthropic_adapter import AnthropicAdapter
from browserpilot.providers.base import ModelProvider
from browserpilot.providers.fake import ScriptedProvider
from browserpilot.providers.openai_compat_adapter import OpenAICompatAdapter


class UnknownProviderError(ValueError):
    """The configured provider name has no registered factory."""


class ProviderConfigError(ValueError):
    """The configuration for a selected provider is incomplete or refused (checked at startup)."""


ProviderFactory = Callable[..., ModelProvider]


def _scripted(*, script_path: str | Path | None = None, **_: Any) -> ModelProvider:
    if script_path is None:
        raise ValueError("scripted provider requires script_path (BP_ORCH_SCRIPT_PATH)")
    return ScriptedProvider.from_file(script_path)


def _anthropic(**kw: Any) -> ModelProvider:
    api_key, model = kw.get("anthropic_api_key"), kw.get("model")
    if not api_key:
        raise ProviderConfigError(
            "anthropic provider requires anthropic_api_key (BP_ORCH_ANTHROPIC_API_KEY)"
        )
    if not model:
        raise ProviderConfigError("anthropic provider requires model (BP_ORCH_MODEL)")
    return AnthropicAdapter(
        api_key=str(api_key), model=str(model), base_url=kw.get("anthropic_base_url")
    )


def _openai_compatible(**kw: Any) -> ModelProvider:
    key, model, base_url = kw.get("openai_api_key"), kw.get("model"), kw.get("openai_base_url")
    if not key:
        raise ProviderConfigError(
            "openai_compatible provider requires openai_api_key (BP_ORCH_OPENAI_API_KEY)"
        )
    if not model:
        raise ProviderConfigError("openai_compatible provider requires model (BP_ORCH_MODEL)")
    if not base_url:
        raise ProviderConfigError(
            "openai_compatible provider requires openai_base_url (BP_ORCH_OPENAI_BASE_URL)"
        )
    mode = str(kw.get("openai_structured_mode") or "tools")
    if mode not in ("tools", "json_schema"):
        raise ProviderConfigError(
            f"openai_compatible structured mode {mode!r} is not supported; use "
            "'tools' or 'json_schema' (json_object is refused: it sends unstructured JSON)"
        )
    return OpenAICompatAdapter(
        api_key=str(key), model=str(model), base_url=str(base_url), structured_mode=mode
    )


_FACTORIES: dict[str, ProviderFactory] = {
    "scripted": _scripted,
    "anthropic": _anthropic,
    "openai_compatible": _openai_compatible,
}


def register(name: str, factory: ProviderFactory) -> None:
    _FACTORIES[name] = factory


def supported() -> list[str]:
    return sorted(_FACTORIES)


def create_provider(name: str, config: Mapping[str, Any] | None = None) -> ModelProvider:
    factory = _FACTORIES.get(name)
    if factory is None:
        raise UnknownProviderError(f"unknown provider {name!r}")
    return factory(**dict(config or {}))
