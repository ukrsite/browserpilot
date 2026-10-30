"""TaskParams (FR-43, FR-57) and the LLM-facing ExtractedParams shape."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

Currency = Literal["USD", "EUR", "GBP", "CAD", "AUD"]
CURRENCIES: tuple[str, ...] = ("USD", "EUR", "GBP", "CAD", "AUD")
RecordKind = Literal["customer", "job", "invoice"]

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,9})\.[0-9]{2}$"

Email = Annotated[str, StringConstraints(max_length=254, pattern=EMAIL_PATTERN)]
Amount = Annotated[str, StringConstraints(pattern=AMOUNT_PATTERN)]

UnsupportedIntent = Literal[
    "send", "finalize", "issue", "email", "pay", "refund", "delete", "edit", "other_application"
]


class TaskScope(StrEnum):
    """One scalar, cumulative: customer < job < invoice (FR-57)."""

    CUSTOMER = "customer"
    JOB = "job"
    INVOICE = "invoice"

    @property
    def rank(self) -> int:
        return _SCOPE_RANK[self.value]

    def permits(self, kind: str) -> bool:
        """True when creating a record of ``kind`` is within this scope."""
        kind_rank = _SCOPE_RANK.get(kind)
        return kind_rank is not None and kind_rank <= self.rank


_SCOPE_RANK: dict[str, int] = {"customer": 0, "job": 1, "invoice": 2}


class CustomerParams(BaseModel):
    model_config = STRICT
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    name_normalized: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    email: Email | None = None


class JobParams(BaseModel):
    model_config = STRICT
    description: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class InvoiceParams(BaseModel):
    model_config = STRICT
    amount: Amount
    currency: Currency


class TaskParams(BaseModel):
    model_config = STRICT
    # strict=False: JSON/JSONB input carries the scope as a plain string.
    scope: Annotated[TaskScope, Field(strict=False)]
    customer: CustomerParams
    job: JobParams | None = None
    invoice: InvoiceParams | None = None

    @model_validator(mode="after")
    def _scope_requires_fields(self) -> Self:
        if self.scope.rank >= TaskScope.JOB.rank and self.job is None:
            raise ValueError("scope job/invoice requires job")
        if self.scope.rank >= TaskScope.INVOICE.rank and self.invoice is None:
            raise ValueError("scope invoice requires invoice")
        return self


class ExtractedCustomer(BaseModel):
    model_config = STRICT
    name: Annotated[str, StringConstraints(max_length=200)] | None = None
    email: Annotated[str, StringConstraints(max_length=254)] | None = None


class ExtractedJob(BaseModel):
    model_config = STRICT
    description: Annotated[str, StringConstraints(max_length=500)] | None = None


class ExtractedInvoice(BaseModel):
    model_config = STRICT
    amount: Annotated[str, StringConstraints(max_length=32)] | None = None
    currency: Annotated[str, StringConstraints(max_length=8)] | None = None


class ExtractedParams(BaseModel):
    """LLM extraction output: supplied fields plus the requested scope (never inferred)."""

    model_config = STRICT
    requested_scope: Annotated[TaskScope, Field(strict=False)]
    customer: ExtractedCustomer | None = None
    job: ExtractedJob | None = None
    invoice: ExtractedInvoice | None = None
    unsupported_intent: UnsupportedIntent | None = Field(default=None)
