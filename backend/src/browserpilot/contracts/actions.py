"""Typed browser action union (8 actions), ActionEnvelope (API contracts section 8)."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

ACTION_SCHEMA_VERSION = "1"

STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

REF_PATTERN = r"^s[0-9]{1,6}e[0-9]{1,4}$"
SECRET_REF_PATTERN = r"^[a-z][a-z0-9_]{2,40}$"  # noqa: S105

Ref = Annotated[str, StringConstraints(pattern=REF_PATTERN)]
SecretRef = Annotated[str, StringConstraints(pattern=SECRET_REF_PATTERN)]
Rationale = Annotated[str, StringConstraints(max_length=300)]


class Navigate(BaseModel):
    model_config = STRICT
    type: Literal["navigate"]
    url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    rationale: Rationale | None = None


class Click(BaseModel):
    model_config = STRICT
    type: Literal["click"]
    target: Ref
    rationale: Rationale | None = None


class Fill(BaseModel):
    model_config = STRICT
    type: Literal["fill"]
    target: Ref
    text: Annotated[str, StringConstraints(max_length=2000)] | None = None
    value_ref: SecretRef | None = None
    rationale: Rationale | None = None

    @model_validator(mode="after")
    def _exactly_one_value(self) -> Self:
        if (self.text is None) == (self.value_ref is None):
            raise ValueError("fill requires exactly one of text or value_ref")
        return self


class Select(BaseModel):
    model_config = STRICT
    type: Literal["select"]
    target: Ref
    option: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    rationale: Rationale | None = None


Text200 = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class TextVisible(BaseModel):
    model_config = STRICT
    kind: Literal["text_visible"]
    text: Text200


class TextHidden(BaseModel):
    model_config = STRICT
    kind: Literal["text_hidden"]
    text: Text200


class ElementVisible(BaseModel):
    model_config = STRICT
    kind: Literal["element_visible"]
    target: Ref


class LoadIdle(BaseModel):
    model_config = STRICT
    kind: Literal["load_idle"]


WaitCondition = Annotated[
    TextVisible | TextHidden | ElementVisible | LoadIdle, Field(discriminator="kind")
]


class WaitFor(BaseModel):
    model_config = STRICT
    type: Literal["wait_for"]
    condition: WaitCondition
    timeout_ms: Annotated[int, Field(ge=100, le=10000)]
    rationale: Rationale | None = None


class ReadSnapshot(BaseModel):
    model_config = STRICT
    type: Literal["read_snapshot"]
    rationale: Rationale | None = None


class RequestApproval(BaseModel):
    model_config = STRICT
    type: Literal["request_approval"]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    rationale: Rationale | None = None


class Finish(BaseModel):
    model_config = STRICT
    type: Literal["finish"]
    outcome: Literal["completed", "cannot_complete"]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    rationale: Rationale | None = None


Action = Annotated[
    Navigate | Click | Fill | Select | WaitFor | ReadSnapshot | RequestApproval | Finish,
    Field(discriminator="type"),
]

# Actions that reach the browser worker (finish and request_approval never do).
WorkerAction = Annotated[
    Navigate | Click | Fill | Select | WaitFor | ReadSnapshot, Field(discriminator="type")
]

ACTION_TYPES: frozenset[str] = frozenset(
    {
        "navigate",
        "click",
        "fill",
        "select",
        "wait_for",
        "read_snapshot",
        "request_approval",
        "finish",
    }
)

ActionModel = Navigate | Click | Fill | Select | WaitFor | ReadSnapshot | RequestApproval | Finish


class ActionEnvelope(BaseModel):
    """Top-level tool-input shape ``{"action": <Action>}``."""

    model_config = STRICT
    action: Action


ACTION_ADAPTER: TypeAdapter[ActionModel] = TypeAdapter(Action)
WORKER_ACTION_ADAPTER: TypeAdapter[Navigate | Click | Fill | Select | WaitFor | ReadSnapshot] = (
    TypeAdapter(WorkerAction)
)
