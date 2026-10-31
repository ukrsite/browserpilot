"""Provider base: the contract types plus the small helpers both adapters share.

Adapters raise typed errors and never retry (the SDKs run with ``max_retries=0``); retries live
only in ``orchestrator.llm.gateway``. Error messages built here carry the HTTP status and nothing
else: no headers, no key, no request or response body (NFR-1, ST-11).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from browserpilot.contracts.provider import (
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderError,
    ProviderRefusal,
    ProviderTemperatureUnsupported,
    ProviderTransientError,
    StopReason,
    StructuredRequest,
    StructuredResponse,
    Usage,
)

__all__ = [
    "ModelProvider",
    "ProviderAuthError",
    "ProviderBadRequestError",
    "ProviderError",
    "ProviderRefusal",
    "ProviderTemperatureUnsupported",
    "ProviderTransientError",
    "StopReason",
    "StructuredRequest",
    "StructuredResponse",
    "map_status_error",
    "merge_tool_inputs",
    "parse_retry_after",
    "quiet_sdk_logging",
    "usage_from",
]


def quiet_sdk_logging(name: str) -> None:
    """TC-P.9: provider SDKs dump request/response headers at DEBUG. Keep an SDK's own logger at
    INFO or above so a process-wide DEBUG level can never echo keys or page text into the log
    stream (ST-11). Never raises a stricter explicit setting."""
    logger = logging.getLogger(name)
    if logger.level == logging.NOTSET or logger.level < logging.INFO:
        logger.setLevel(logging.INFO)

_TRANSIENT_STATUSES = frozenset({408, 409, 425, 429})


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a ``Retry-After`` header; an HTTP-date or garbage is ignored (``None``)."""
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    return seconds if 0 <= seconds < float("inf") else None


def map_status_error(
    provider: str, status: int, headers: Mapping[str, str] | None = None
) -> ProviderError:
    """HTTP status to a typed error. Only the status is ever put in the message."""
    if status in (401, 403):
        return ProviderAuthError(f"{provider} rejected the credentials (HTTP {status})")
    if status in _TRANSIENT_STATUSES or status >= 500:
        retry_after = parse_retry_after((headers or {}).get("retry-after"))
        return ProviderTransientError(
            f"{provider} transient error (HTTP {status})", retry_after_s=retry_after
        )
    return ProviderBadRequestError(f"{provider} rejected the request (HTTP {status})")


def merge_tool_inputs(inputs: Sequence[Any]) -> dict[str, Any] | None:
    """One tool call -> its input object; several -> ``{"action": [..]}`` so validation records one
    invalid ``multiple_actions`` step and nothing executes (UC-8-E11)."""
    if not inputs:
        return None
    if len(inputs) == 1:
        return inputs[0] if isinstance(inputs[0], dict) else None
    return {"action": [i.get("action", i) if isinstance(i, dict) else i for i in inputs]}


def usage_from(value: Any, input_key: str, output_key: str) -> Usage | None:
    """``Usage`` from a provider usage object; ``None`` when it was omitted or mangled."""
    if not isinstance(value, dict):
        return None
    tokens_in, tokens_out = value.get(input_key), value.get(output_key)
    if (
        isinstance(tokens_in, int)
        and isinstance(tokens_out, int)
        and not isinstance(tokens_in, bool)
        and not isinstance(tokens_out, bool)
        and tokens_in >= 0
        and tokens_out >= 0
    ):
        return Usage(input_tokens=tokens_in, output_tokens=tokens_out)
    return None
