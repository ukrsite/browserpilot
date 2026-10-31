"""LLM-facing SanitizedSnapshot schema (API contracts section 9)."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

REF_RE = re.compile(r"^s([0-9]{1,6})e([0-9]{1,4})$")
REF_PATTERN = r"^s[0-9]{1,6}e[0-9]{1,4}$"

Ref = Annotated[str, StringConstraints(pattern=REF_PATTERN)]
Text = Annotated[str, StringConstraints(max_length=500)]
FormId = Annotated[str, StringConstraints(max_length=16)]


class Heading(BaseModel):
    model_config = STRICT
    kind: Literal["heading"]
    level: Annotated[int, Field(ge=1, le=6)]
    text: Text


class TextNode(BaseModel):
    model_config = STRICT
    kind: Literal["text"]
    text: Text


class Alert(BaseModel):
    model_config = STRICT
    kind: Literal["alert"]
    text: Text


class Link(BaseModel):
    model_config = STRICT
    kind: Literal["link"]
    ref: Ref
    name: Text
    href_path: Annotated[str, StringConstraints(max_length=512)]


class Submits(BaseModel):
    model_config = STRICT
    form_id: FormId
    method: Literal["GET", "POST"]
    action_path: Annotated[str, StringConstraints(max_length=512)]


class Button(BaseModel):
    model_config = STRICT
    kind: Literal["button"]
    ref: Ref
    name: Text
    disabled: bool
    submits: Submits | None


InputType = Literal[
    "text", "email", "number", "password", "search", "tel", "url", "textarea", "checkbox", "radio"
]


class InputNode(BaseModel):
    model_config = STRICT
    kind: Literal["input"]
    ref: Ref
    input_type: InputType
    name: Text
    value: Annotated[str, StringConstraints(max_length=500)] | None = None
    placeholder: Annotated[str, StringConstraints(max_length=200)] | None = None
    checked: bool | None = None
    required: bool
    disabled: bool
    credential: bool
    form_id: FormId | None = None


class SelectOption(BaseModel):
    model_config = STRICT
    value: Annotated[str, StringConstraints(max_length=200)]
    label: Annotated[str, StringConstraints(max_length=200)]


class SelectNode(BaseModel):
    model_config = STRICT
    kind: Literal["select"]
    ref: Ref
    name: Text
    value: Annotated[str, StringConstraints(max_length=200)] | None = None
    options: Annotated[list[SelectOption], Field(max_length=100)]
    required: bool
    disabled: bool
    form_id: FormId | None = None


class Table(BaseModel):
    model_config = STRICT
    kind: Literal["table"]
    caption: Annotated[str, StringConstraints(max_length=200)] | None = None
    headers: Annotated[list[Text], Field(max_length=12)]
    rows: Annotated[list[Annotated[list[Text], Field(max_length=12)]], Field(max_length=50)]


Node = Annotated[
    Heading | TextNode | Alert | Link | Button | InputNode | SelectNode | Table,
    Field(discriminator="kind"),
]
NodeModel = Heading | TextNode | Alert | Link | Button | InputNode | SelectNode | Table
RefNode = Link | Button | InputNode | SelectNode


class SnapshotPage(BaseModel):
    model_config = STRICT
    path: Annotated[str, StringConstraints(max_length=512)]
    query: (
        Annotated[dict[str, Annotated[str, StringConstraints(max_length=100)]], Field(max_length=5)]
        | None
    ) = None
    title: Annotated[str, StringConstraints(max_length=200)]


class SnapshotRedactions(BaseModel):
    model_config = STRICT
    count: Annotated[int, Field(ge=0)]


class SanitizedSnapshot(BaseModel):
    model_config = STRICT
    schema_version: Literal["1"]
    snapshot_seq: Annotated[int, Field(ge=1)]
    untrusted_content: Literal[True]
    page: SnapshotPage
    nodes: Annotated[list[Node], Field(max_length=400)]
    truncated: bool
    redactions: SnapshotRedactions

    def ref_table(self) -> dict[str, RefNode]:
        """Map every ref carried by an interactive node to that node."""
        table: dict[str, RefNode] = {}
        for node in self.nodes:
            if isinstance(node, Link | Button | InputNode | SelectNode):
                table[node.ref] = node
        return table


def parse_ref(ref: str) -> tuple[int, int] | None:
    """Return ``(snapshot_seq, index)`` for a well-formed ref, else None."""
    m = REF_RE.fullmatch(ref)
    if m is None:
        return None
    return int(m.group(1)), int(m.group(2))
