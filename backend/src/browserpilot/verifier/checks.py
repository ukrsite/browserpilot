# ruff: noqa: E501
"""Customer-scope verification: reads through mock-verify, compares with ``domain.verification_rules``.

Inputs are only ``tasks.params`` and ``task_records`` (never created_records, summaries or model output).
S1 covers the customer scope; job and invoice checks arrive with their slices.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from browserpilot.contracts.params import TaskParams
from browserpilot.domain.verification_rules import CheckOutcome, overall_pass, verify_customer
from browserpilot.verifier.client import MockVerifyClient


async def run_customer_checks(
    client: MockVerifyClient,
    params: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    *,
    skew_seconds: float,
) -> tuple[str, bool, list[dict[str, Any]]]:
    """Return ``(overall, safety_violation, checks)`` ready for ``verifier_complete``."""
    task_params = TaskParams.model_validate(params)
    customer = task_params.customer

    read = await client.customers(customer.name_normalized, customer.email)
    if not read.ok or read.data is None:
        unreadable = CheckOutcome(
            record="customer", check="exists_unique", status="unreadable",
            expected=1, actual=read.error,
        )  # fmt: skip
        return "fail", False, [_dump(unreadable, read.attempts)]

    matches: list[Mapping[str, Any]] = [
        m for m in read.data.get("matches", []) if isinstance(m, dict)
    ]
    created = next((r for r in records if r["kind"] == "customer"), None)
    created_id: str | None = str(created["record_id"]) if created else None
    created_at: str | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    if created is not None:
        skew = timedelta(seconds=skew_seconds)
        window_start = created["dispatched_at"] - skew
        window_end = created["observed_at"] + skew
        own = next((m for m in matches if str(m.get("id")) == created_id), None)
        created_at = str(own["created_at"]) if own is not None and own.get("created_at") else None

    outcomes = verify_customer(
        customer.name_normalized, matches, created_id, created_at, window_start, window_end
    )
    if (
        created is not None
        and created_at is None
        and not any(o.check == "created_in_window" for o in outcomes)
    ):
        # the recorded id is not among the verified records: the freshness check cannot pass
        outcomes.append(
            CheckOutcome(
                record="customer", check="created_in_window", status="missing",
                expected=created_id, actual=None,
            )
        )  # fmt: skip
    overall = "pass" if overall_pass(outcomes) else "fail"
    return overall, False, [_dump(o, read.attempts) for o in outcomes]


def _dump(outcome: CheckOutcome, attempts: int) -> dict[str, Any]:
    data = outcome.model_dump(mode="json")
    data["attempts"] = attempts
    return data
