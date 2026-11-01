"""Pure browser-profile model (no YAML here: C1). Fields added by S3/S5 have defaults."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

CFG = ConfigDict(extra="forbid", frozen=True)

ProfileId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{2,40}$")]
RecordKind = Literal["customer", "job", "invoice"]


class RecordExtractor(BaseModel):
    """Deterministic record-id extraction from the post-submit URL path (named group ``id``)."""

    model_config = CFG
    kind: RecordKind
    url_path_regex: str | None = None
    selector: str | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.url_path_regex is None and self.selector is None:
            raise ValueError("extractor needs url_path_regex or selector")
        return self


class FormFieldSpec(BaseModel):
    model_config = CFG
    label: str
    param: str | None = None  # dotted TaskParams path, e.g. "customer.name"


class RecordForm(BaseModel):
    """A create form: where it lives, its fields (by logical name) and its submit control."""

    model_config = CFG
    path: str
    fields: dict[str, FormFieldSpec]
    submit_label: str


class CustomerSearch(BaseModel):
    """Configuration for the worker's deterministic find_customer search (5.2a)."""

    model_config = CFG
    path: str
    query_param: str = "q"
    row_selector: str
    name_selector: str
    email_selector: str | None = None
    id_href_regex: str
    max_pages: Annotated[int, Field(ge=1, le=50)] = 10
    page_size: Annotated[int, Field(ge=1, le=200)] = 50


class DetectorConfig(BaseModel):
    """Placeholder for S5 detectors; defaults keep earlier profiles valid."""

    model_config = CFG
    mfa_paths: list[str] = Field(default_factory=list)
    captcha_paths: list[str] = Field(default_factory=list)


class BrowserProfile(BaseModel):
    model_config = CFG
    id: ProfileId
    display_name: str
    origin: str
    allowed_path_prefixes: Annotated[list[str], Field(min_length=1)]
    login_path: str
    default_currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    credential_ref_names: list[str]
    login_failure_text: str = "Invalid username or password"
    nonsensitive_form_actions: list[str] = Field(default_factory=list)
    record_forms: dict[str, RecordKind] = Field(default_factory=dict)  # action_path -> kind
    record_extractors: list[RecordExtractor] = Field(default_factory=list)
    antiforgery_fields: list[str] = Field(default_factory=list)
    field_param_map: dict[str, dict[str, str]] = Field(
        default_factory=dict
    )  # action_path -> field -> param path
    customer_form: RecordForm | None = None
    customer_search: CustomerSearch | None = None
    unrecoverable_errors: list[str] = Field(default_factory=list)
    detectors: DetectorConfig = Field(default_factory=DetectorConfig)
    enabled: bool = True

    @property
    def login_url(self) -> str:
        return self.origin + self.login_path
