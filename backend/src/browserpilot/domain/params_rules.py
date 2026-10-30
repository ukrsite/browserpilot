"""Param normalisation (FR-54), scope screen (FR-45) and TaskParams assembly (FR-43/44)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from browserpilot.contracts.params import (
    CURRENCIES,
    CustomerParams,
    ExtractedParams,
    InvoiceParams,
    JobParams,
    TaskParams,
    TaskScope,
)
from browserpilot.contracts.reasons import FailureReason

_WS = re.compile(r"\s+")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_AMOUNT_IN = re.compile(r"^[0-9]+(\.[0-9]{1,2})?$")

FORBIDDEN_WORDS: tuple[str, ...] = (
    "send", "email", "mail", "finalize", "finalise", "issue", "pay", "refund", "charge",
    "delete", "remove", "edit", "update", "cancel invoice",
)  # fmt: skip
_FORBIDDEN_RE = re.compile(
    r"(?<![\w])(?:"
    + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in FORBIDDEN_WORDS)
    + r")(?![\w])",
    re.IGNORECASE,
)
_EMAIL_ADDR = re.compile(r"[^@\s]+@[^@\s]+")
_URL = re.compile(r"[a-z][a-z0-9+.-]*://[^\s/?#]+", re.IGNORECASE)
_BARE_HOST = re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?![\w-])", re.IGNORECASE)


class ParamsRuleError(Exception):
    """Carries the FR-48 code the task must fail with."""

    def __init__(self, code: FailureReason, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def collapse_whitespace(value: str) -> str:
    """Trim and collapse internal whitespace (display form of a name)."""
    return _WS.sub(" ", value).strip()


def normalize_name(value: str) -> str:
    """FR-54 comparison key: trim, collapse whitespace, case-insensitive."""
    return collapse_whitespace(value).casefold()


def names_match(a: str, b: str) -> bool:
    return normalize_name(a) == normalize_name(b)


@dataclass(frozen=True)
class ScreenResult:
    blocked: bool
    matched: str | None = None


def _host_of(token: str) -> str:
    token = token.split("://", 1)[-1]
    return token.split(":", 1)[0].lower()


def scope_screen(instruction: str, allowed_hosts: Iterable[str] = ()) -> ScreenResult:
    """Conservative keyword screen; false positives fail safe (UC-2-E3)."""
    m = _FORBIDDEN_RE.search(instruction)
    if m:
        return ScreenResult(True, collapse_whitespace(m.group(0)).lower())
    hosts = {h.lower() for h in allowed_hosts}
    for um in _URL.finditer(instruction):
        if _host_of(um.group(0)) not in hosts:
            return ScreenResult(True, "url")
    without_addresses = _EMAIL_ADDR.sub(" ", instruction)
    without_urls = _URL.sub(" ", without_addresses)
    for hm in _BARE_HOST.finditer(without_urls):
        if hm.group(0).lower() not in hosts:
            return ScreenResult(True, "host")
    return ScreenResult(False)


def normalize_amount(raw: str) -> str:
    """Positive amount with at most 2 fractional digits, rendered with exactly 2. Never rounds."""
    text = raw.strip()
    if not _AMOUNT_IN.match(text):
        raise ParamsRuleError(
            FailureReason.INSUFFICIENT_TASK_DETAILS,
            "amount is not a valid decimal with at most 2 fractional digits",
        )
    try:
        value = Decimal(text)
    except InvalidOperation as exc:  # pragma: no cover - regex already guards
        raise ParamsRuleError(
            FailureReason.INSUFFICIENT_TASK_DETAILS, "amount is not a number"
        ) from exc
    if value <= 0:
        raise ParamsRuleError(FailureReason.INSUFFICIENT_TASK_DETAILS, "amount must be positive")
    if len(text.split(".")[0].lstrip("0") or "0") > 10:
        raise ParamsRuleError(FailureReason.INSUFFICIENT_TASK_DETAILS, "amount is too large")
    return f"{value.quantize(Decimal('0.01'))}"


def build_task_params(extracted: ExtractedParams, default_currency: str) -> TaskParams:
    """Steps 3-4 of 5.3: normalise, validate, and require every field of the requested scope."""
    if extracted.unsupported_intent is not None:
        raise ParamsRuleError(FailureReason.UNSUPPORTED_REQUEST, "unsupported intent")
    scope = extracted.requested_scope
    ec = extracted.customer
    if ec is None or ec.name is None or not collapse_whitespace(ec.name):
        raise ParamsRuleError(FailureReason.INSUFFICIENT_TASK_DETAILS, "customer name is required")
    name = collapse_whitespace(ec.name)
    email: str | None = None
    if ec.email is not None and ec.email.strip():
        email = ec.email.strip()
        if not _EMAIL.match(email) or len(email) > 254:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS, "customer email is not valid"
            )
    customer = CustomerParams(name=name, name_normalized=normalize_name(name), email=email)

    job: JobParams | None = None
    invoice: InvoiceParams | None = None
    if scope.rank >= TaskScope.JOB.rank:
        desc = (
            collapse_whitespace(extracted.job.description)
            if extracted.job and extracted.job.description
            else ""
        )
        if not desc:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS, "job description is required"
            )
        job = JobParams(description=desc)
    if scope.rank >= TaskScope.INVOICE.rank:
        inv = extracted.invoice
        if inv is None or inv.amount is None:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS, "invoice amount is required"
            )
        currency = (inv.currency or default_currency).strip().upper()
        if currency not in CURRENCIES:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS, "currency is not supported"
            )
        invoice = InvoiceParams(amount=normalize_amount(inv.amount), currency=currency)
    return TaskParams(scope=scope, customer=customer, job=job, invoice=invoice)


# --- find_customer (FR-54, FR-64) --------------------------------------------------------------

CustomerDecision = Literal["create", "reuse", "ambiguous"]


def match_customers(
    rows: Iterable[Mapping[str, str | None]], name_normalized: str, email: str | None = None
) -> list[Mapping[str, str | None]]:
    """Exact match on the normalised name (and on email when given). No fuzzy matching."""
    key = normalize_name(name_normalized)
    out: list[Mapping[str, str | None]] = []
    for row in rows:
        row_name = row.get("name")
        if row_name is None or normalize_name(row_name) != key:
            continue
        if email is not None:
            row_email = row.get("email")
            if row_email is None or row_email.strip().casefold() != email.strip().casefold():
                continue
        out.append(row)
    return out


def customer_decision(count: int) -> CustomerDecision:
    if count == 0:
        return "create"
    if count == 1:
        return "reuse"
    return "ambiguous"
