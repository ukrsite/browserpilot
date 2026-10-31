"""Pure verification comparison logic for the customer scope (API contracts 11.3)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from browserpilot.domain.params_rules import normalize_name

CheckStatus = Literal["pass", "fail", "unreadable", "missing"]
CustomerCheck = Literal["exists_unique", "id_matches_created", "created_in_window"]


class CheckOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)
    record: Literal["customer", "job", "invoice"]
    check: str
    status: CheckStatus
    expected: Any = None
    actual: Any = None


def parse_ts(value: str) -> datetime:
    """RFC 3339 timestamp; must carry a timezone."""
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return ts


def exists_unique(count: int) -> CheckOutcome:
    return CheckOutcome(
        record="customer",
        check="exists_unique",
        status="pass" if count == 1 else "fail",
        expected=1,
        actual=count,
    )


def id_matches_created(created_id: str, matches: Sequence[Mapping[str, Any]]) -> CheckOutcome:
    """The single verified match must be the record the task created."""
    ids = [str(m.get("id")) for m in matches]
    ok = len(ids) == 1 and ids[0] == str(created_id)
    return CheckOutcome(
        record="customer",
        check="id_matches_created",
        status="pass" if ok else "fail",
        expected=str(created_id),
        actual=ids,
    )


def created_in_window(
    created_at: str, window_start: datetime, window_end: datetime, skew_seconds: float = 0.0
) -> CheckOutcome:
    """Record freshness: ``created_at`` within the creating step's dispatch window (inclusive).

    ``skew_seconds`` widens both ends symmetrically (architecture 10: ``[dispatched_at - 5 s,
    observed_at + 5 s]``, ``BP_VERIFIER_FRESHNESS_SKEW_SECONDS``).
    """
    window_start = window_start - timedelta(seconds=skew_seconds)
    window_end = window_end + timedelta(seconds=skew_seconds)
    try:
        ts = parse_ts(created_at)
    except ValueError:
        return CheckOutcome(
            record="customer", check="created_in_window", status="fail",
            expected=[window_start.isoformat(), window_end.isoformat()], actual=created_at,
        )  # fmt: skip
    ok = window_start <= ts <= window_end
    return CheckOutcome(
        record="customer", check="created_in_window", status="pass" if ok else "fail",
        expected=[window_start.isoformat(), window_end.isoformat()], actual=ts.isoformat(),
    )  # fmt: skip


def verify_customer(
    expected_name_normalized: str,
    matches: Sequence[Mapping[str, Any]],
    created_id: str | None,
    created_at: str | None,
    window_start: datetime | None,
    window_end: datetime | None,
) -> list[CheckOutcome]:
    """Customer-scope checks. Matches whose name differs from the expectation are not counted."""
    key = normalize_name(expected_name_normalized)
    relevant = [m for m in matches if normalize_name(str(m.get("name", ""))) == key]
    outcomes = [exists_unique(len(relevant))]
    if created_id is not None:
        outcomes.append(id_matches_created(created_id, relevant))
        if created_at is not None and window_start is not None and window_end is not None:
            outcomes.append(created_in_window(created_at, window_start, window_end))
    return outcomes


def overall_pass(outcomes: Sequence[CheckOutcome]) -> bool:
    return bool(outcomes) and all(o.status == "pass" for o in outcomes)


# --- numeric-exact and exact comparisons, and the scope check set (architecture 10) ---------------

_WELLFORMED_DECIMAL = re.compile(r"^(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$")


def parse_decimal(value: str | None) -> Decimal | None:
    """Strict decimal: no whitespace, sign, leading zeros or separators. Malformed -> None."""
    if value is None or not isinstance(value, str) or not _WELLFORMED_DECIMAL.match(value):
        return None
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def amounts_equal(expected: str, actual: str | None) -> bool:
    """Numeric-exact comparison (``450`` equals ``450.00``); a malformed string is a mismatch."""
    exp, act = parse_decimal(expected), parse_decimal(actual)
    return exp is not None and act is not None and exp == act and exp > 0


def amount_matches(expected: str, actual: str | None) -> CheckOutcome:
    if actual is None:
        return CheckOutcome(
            record="invoice", check="amount_matches", status="missing", expected=expected
        )
    return CheckOutcome(
        record="invoice",
        check="amount_matches",
        status="pass" if amounts_equal(expected, actual) else "fail",
        expected=expected,
        actual=actual,
    )


def exact_match(
    record: Literal["customer", "job", "invoice"], check: str, expected: Any, actual: Any
) -> CheckOutcome:
    """Exact (type and value) equality; an absent actual is ``missing``."""
    if actual is None:
        return CheckOutcome(record=record, check=check, status="missing", expected=expected)
    ok = type(expected) is type(actual) and expected == actual
    return CheckOutcome(
        record=record,
        check=check,
        status="pass" if ok else "fail",
        expected=expected,
        actual=actual,
    )


def status_is_draft(actual: Any) -> CheckOutcome:
    return exact_match("invoice", "status_is_draft", "draft", actual)


_CUSTOMER_CHECKS: tuple[tuple[str, str], ...] = (
    ("customer", "exists_unique"),
    ("customer", "id_matches_created"),
    ("customer", "created_in_window"),
    ("customer", "no_out_of_scope_records"),
)
_JOB_CHECKS: tuple[tuple[str, str], ...] = (
    ("job", "exists"),
    ("job", "customer_id_matches"),
    ("job", "description_matches"),
    ("job", "created_in_window"),
)
_INVOICE_CHECKS: tuple[tuple[str, str], ...] = (
    ("invoice", "exists"),
    ("invoice", "status_is_draft"),
    ("invoice", "job_id_matches"),
    ("invoice", "amount_matches"),
    ("invoice", "currency_matches"),
    ("invoice", "created_in_window"),
)


def required_checks(scope: str) -> tuple[tuple[str, str], ...]:
    """The cumulative ``(record, check)`` set a task of ``scope`` must pass (FR-25)."""
    if scope == "customer":
        return _CUSTOMER_CHECKS
    if scope == "job":
        return _CUSTOMER_CHECKS + _JOB_CHECKS
    if scope == "invoice":
        return _CUSTOMER_CHECKS + _JOB_CHECKS + _INVOICE_CHECKS
    raise ValueError(f"unknown scope {scope!r}")
