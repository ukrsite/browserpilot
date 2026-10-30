"""Provider registry: name -> factory, config-only selection (FR-8). Adapters join in S3."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from browserpilot.providers.base import ModelProvider
from browserpilot.providers.fake import ScriptedProvider


class UnknownProviderError(ValueError):
    """The configured provider name has no registered factory."""


ProviderFactory = Callable[..., ModelProvider]


def _scripted(*, script_path: str | Path | None = None, **_: Any) -> ModelProvider:
    if script_path is None:
        raise ValueError("scripted provider requires script_path (BP_ORCH_SCRIPT_PATH)")
    return ScriptedProvider.from_file(script_path)


_FACTORIES: dict[str, ProviderFactory] = {"scripted": _scripted}


def register(name: str, factory: ProviderFactory) -> None:
    _FACTORIES[name] = factory


def supported() -> list[str]:
    return sorted(_FACTORIES)


def create_provider(name: str, config: Mapping[str, Any] | None = None) -> ModelProvider:
    factory = _FACTORIES.get(name)
    if factory is None:
        raise UnknownProviderError(f"unknown provider {name!r}")
    return factory(**dict(config or {}))
