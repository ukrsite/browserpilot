"""Model-provider interface contract (API contracts section 10)."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

ProviderName = Literal["anthropic", "openai_compatible", "scripted"]
Purpose = Literal["next_action", "param_extraction"]
StopReason = Literal["tool_use", "end_turn", "length", "other"]


class Message(BaseModel):
    model_config = STRICT
    role: Literal["user", "assistant"]
    content: str


class OutputSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: Literal["propose_action", "extract_params"]
    json_schema: dict[str, Any]


class StructuredRequest(BaseModel):
    """Frozen request. Only ContextBuilder constructs it (capability token lives there, S3)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    purpose: Purpose
    system: str
    prompt_template_version: str = "v1"
    messages: list[Message]
    output_schema: OutputSchema
    temperature: float = 0
    max_output_tokens: Annotated[int, Field(ge=1)] = 1024
    timeout_s: Annotated[int, Field(ge=1)] = 60


class Usage(BaseModel):
    model_config = STRICT
    input_tokens: Annotated[int, Field(ge=0)]
    output_tokens: Annotated[int, Field(ge=0)]


class StructuredResponse(BaseModel):
    """``parsed`` is the unvalidated tool input / JSON object. No refusal stop reason exists."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    parsed: dict[str, Any] | None = None
    raw_text: str | None = None
    usage: Usage | None = None
    model: str
    model_version: str | None = None
    stop_reason: StopReason
    provider_request_id: str | None = None
    latency_ms: Annotated[int, Field(ge=0)] = 0


class ProviderError(Exception):
    """Base for typed adapter errors (never swallowed or retried inside an adapter)."""


class ProviderTransientError(ProviderError):
    """Timeout, connection error, HTTP 429 or 5xx."""

    def __init__(
        self, message: str = "transient provider error", retry_after_s: float | None = None
    ) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class ProviderAuthError(ProviderError):
    """HTTP 401 or 403. No retry."""


class ProviderBadRequestError(ProviderError):
    """HTTP 400. No retry."""


class ProviderTemperatureUnsupported(ProviderBadRequestError):
    """HTTP 400 whose ``error.param`` is ``temperature`` (G-18).

    ``min_temperature`` is the minimum the endpoint reported (error message or metadata), if any.
    The adapter only raises it; the gateway decides whether to re-issue once.
    """

    def __init__(
        self, message: str = "temperature unsupported", min_temperature: float | None = None
    ) -> None:
        super().__init__(message)
        self.min_temperature = min_temperature


class ProviderRefusal(ProviderError):
    """Explicit model refusal only; never an empty body."""


class ModelProvider(Protocol):
    name: ProviderName

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse: ...
