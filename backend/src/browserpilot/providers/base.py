"""Provider base: re-exports the contract types (``ModelProvider`` Protocol and typed errors)."""

from __future__ import annotations

from browserpilot.contracts.provider import (
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderRefusal,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
)

__all__ = [
    "ModelProvider",
    "ProviderAuthError",
    "ProviderBadRequestError",
    "ProviderError",
    "ProviderRefusal",
    "ProviderTransientError",
    "StructuredRequest",
    "StructuredResponse",
]
