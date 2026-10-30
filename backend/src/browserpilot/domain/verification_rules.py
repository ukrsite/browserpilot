"""Pure verification comparison logic for the customer scope (API contracts 11.3)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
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
    created_at: str, window_start: datetime, window_end: datetime
) -> CheckOutcome:
    """Record freshness: ``created_at`` within the creating step's dispatch window (inclusive)."""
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
