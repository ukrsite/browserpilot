"""Param normalisation (FR-54), scope screen (FR-45) and TaskParams assembly (FR-43/44)."""

from __future__ import annotations

import re
import unicodedata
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
    """FR-54 comparison key: NFC, trim, collapse whitespace, case-insensitive."""
    folded = collapse_whitespace(unicodedata.normalize("NFC", value)).casefold()
    return unicodedata.normalize("NFC", folded)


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


_AMOUNT_BAD = "amount is not a valid positive decimal with at most 2 fractional digits"
# "$" is ambiguous: the profile default applies
_SYMBOL_CURRENCY = {"$": None, "€": "EUR", "£": "GBP"}
_LEADING_CODE = re.compile(r"([A-Za-z]{3})\s*(?=[0-9])")
_TRAILING_CODE = re.compile(r"(?<=[0-9])\s*([A-Za-z]{3})$")
_NUMERIC = re.compile(r"^[0-9][0-9.,]*$")


def _amount_error(detail: str = _AMOUNT_BAD) -> ParamsRuleError:
    return ParamsRuleError(FailureReason.INSUFFICIENT_TASK_DETAILS, detail)


def _split_number(num: str) -> tuple[str, str]:
    """``(integer digits, fraction digits)`` of ``num``; ambiguous or malformed input raises.

    Fail closed: at most one decimal separator (``.`` or ``,``), followed by 1-2 digits. Thousands
    separators are not accepted (``1,234`` is ambiguous, ``1,000.00`` and ``1.234,56`` are refused),
    and a third fractional digit is over-precision, never rounded.
    """
    if "." in num and "," in num:
        raise _amount_error()
    sep = "." if "." in num else "," if "," in num else ""
    if not sep:
        return num, ""
    parts = num.split(sep)
    if len(parts) != 2 or not parts[0] or not 1 <= len(parts[1]) <= 2:
        raise _amount_error()
    return parts[0], parts[1]


def parse_amount(raw: str) -> tuple[str, str | None]:
    """Normalise an amount string and report the currency it names, if any (``$450``, ``450,00``,
    ``USD 450.00``, ``450 EUR``). Positive, at most 2 fractional digits, never rounded."""
    text = raw.strip()
    currency: str | None = None
    marked = False
    if text and text[0] in _SYMBOL_CURRENCY:
        currency, marked = _SYMBOL_CURRENCY[text[0]], True
        text = text[1:].lstrip(" ")
    if m := _LEADING_CODE.match(text):
        if marked:
            raise _amount_error()
        currency, marked, text = m.group(1).upper(), True, text[m.end() :]
    if m := _TRAILING_CODE.search(text):
        if marked:
            raise _amount_error()
        currency, text = m.group(1).upper(), text[: m.start()]
    if currency is not None and currency not in CURRENCIES:
        raise _amount_error("currency is not supported")
    if not _NUMERIC.match(text):
        raise _amount_error()
    integer, fraction = _split_number(text)
    try:
        value = Decimal(f"{integer}.{fraction}" if fraction else integer)
    except InvalidOperation as exc:  # pragma: no cover - the grammar above already guards
        raise _amount_error() from exc
    if value <= 0:
        raise _amount_error("amount must be positive")
    if len(integer.lstrip("0") or "0") > 10:
        raise _amount_error("amount is too large")
    return f"{value.quantize(Decimal('0.01'))}", currency


def normalize_amount(raw: str) -> str:
    """Positive amount with at most 2 fractional digits, rendered with exactly 2. Never rounds."""
    return parse_amount(raw)[0]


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
        amount, amount_currency = parse_amount(inv.amount)
        explicit = inv.currency.strip().upper() if inv.currency and inv.currency.strip() else None
        if explicit and amount_currency and explicit != amount_currency:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS,
                "amount and currency name different currencies",
            )
        currency = explicit or amount_currency or default_currency.strip().upper()
        if currency not in CURRENCIES:
            raise ParamsRuleError(
                FailureReason.INSUFFICIENT_TASK_DETAILS, "currency is not supported"
            )
        invoice = InvoiceParams(amount=amount, currency=currency)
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
