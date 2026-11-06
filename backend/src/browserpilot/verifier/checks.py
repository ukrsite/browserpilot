# ruff: noqa: E501
"""Verification checks for every scope (contracts 2.6, 11.3): customer, job, invoice, cumulative (FR-57).

Inputs are only ``tasks.params`` and ``task_records`` (never created_records, summaries or model output).
Each logical record is read once through ``client`` (FR-53 retry envelope inside the read) and every check
carries that read's ``attempts`` array; checks needing no read carry one synthetic ``ok`` attempt.
Status vocabulary: ``pass`` / ``fail`` / ``unreadable`` (transport or non-404 HTTP after all attempts) /
``missing`` (a recorded id that never appeared — 404 after all attempts).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from browserpilot.contracts.params import TaskParams
from browserpilot.verifier.client import MockVerifyClient, ReadResult


def _norm(value: str) -> str:
    return " ".join(str(value).split()).casefold()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _chk(
    record: str,
    check: str,
    status: str,
    *,
    expected: Any = None,
    actual: Any = None,
    read: ReadResult | None = None,
) -> dict[str, Any]:
    attempts = (
        list(read.attempts)
        if read is not None
        else [{"at": _now_iso(), "outcome": "ok", "detail": "no read required"}]
    )
    return {
        "record": record,
        "check": check,
        "status": status,
        "expected": expected,
        "actual": actual,
        "attempts": attempts,
    }


def _fail_status(read: ReadResult) -> str:
    """Unreadable after transport/HTTP errors; missing when the id never surfaced (404 to the last try)."""
    if read.attempts and read.attempts[-1]["outcome"] == "not_found":
        return "missing"
    return "unreadable"


def _in_window(created_at: str, start: datetime, end: datetime) -> bool | None:
    try:
        moment = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return start <= moment <= end


def _window_check(
    record_kind: str, row: Mapping[str, Any], rec: Mapping[str, Any], skew: float, read: ReadResult
) -> dict[str, Any]:
    skew_td = timedelta(seconds=skew)
    start, end = rec["dispatched_at"] - skew_td, rec["observed_at"] + skew_td
    created = row.get("created_at")
    if not created:
        return _chk(
            record_kind, "created_in_window", "missing", expected=None, actual=None, read=read
        )
    verdict = _in_window(str(created), start, end)
    expected = f"{start.isoformat()} .. {end.isoformat()}"
    if verdict is None:
        return _chk(
            record_kind,
            "created_in_window",
            "fail",
            expected=expected,
            actual=str(created),
            read=read,
        )
    return _chk(  # fmt: skip
        record_kind, "created_in_window", "pass" if verdict else "fail",
        expected=expected, actual=str(created), read=read,
    )  # fmt: skip


async def run_checks(
    client: MockVerifyClient,
    params: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    *,
    skew_seconds: float,
) -> tuple[str, bool, list[dict[str, Any]]]:
    """Return ``(overall, safety_violation, checks)`` ready for ``verifier_complete``."""
    tp = TaskParams.model_validate(params)
    by_kind: dict[str, Mapping[str, Any] | None] = {
        k: next((r for r in records if r["kind"] == k), None)
        for k in ("customer", "job", "invoice")
    }
    checks: list[dict[str, Any]] = []
    safety = False

    # -- customer: one search read feeds all three checks (FR-53: the read happens at most once) --
    cust_rec = by_kind["customer"]
    cust_found_id: str | None = None
    if cust_rec is None and tp.customer is not None:
        # An existing (found, never created) customer has no task_records row: no freshness check, but one
        # ``exists_unique`` check from this single search still reports against params (TC-7.2; ``verifier_complete``
        # requires a customer check for any pass report) and its id feeds the job's references_customer check.
        search = await client.customers(tp.customer.name_normalized, tp.customer.email)
        if search.ok:
            matches = [m for m in (search.data or {}).get("matches", []) if isinstance(m, dict)]
            cust_found_id = str(matches[0].get("id")) if len(matches) == 1 else None
            checks.append(
                _chk(
                    "customer",
                    "exists_unique",
                    "pass" if len(matches) == 1 else "fail",
                    expected=1,
                    actual=len(matches),
                    read=search,
                )
            )
        else:
            checks.append(
                _chk(
                    "customer",
                    "exists_unique",
                    _fail_status(search),
                    expected=1,
                    actual=search.error,
                    read=search,
                )
            )
    elif cust_rec is not None:
        search = await client.customers(tp.customer.name_normalized, tp.customer.email)
        cust_id = str(cust_rec["record_id"])
        if not search.ok:
            status = _fail_status(search)
            checks.append(
                _chk(
                    "customer",
                    "exists_unique",
                    status,
                    expected=1,
                    actual=search.error,
                    read=search,
                )
            )
            for name in ("id_matches_created", "created_in_window"):
                checks.append(
                    _chk("customer", name, status, expected=cust_id, actual=None, read=search)
                )
        else:
            matches = (
                [m for m in search.data.get("matches", []) if isinstance(m, dict)]
                if search.data
                else []
            )
            own = next((m for m in matches if str(m.get("id")) == cust_id), None)
            checks.append(
                _chk(
                    "customer",
                    "exists_unique",
                    "pass" if len(matches) == 1 else "fail",
                    expected=1,
                    actual=len(matches),
                    read=search,
                )
            )
            checks.append(
                _chk(
                    "customer",
                    "id_matches_created",
                    "pass" if own is not None else "fail",
                    expected=cust_id,
                    actual=str(matches[0].get("id"))
                    if len(matches) == 1 and own is None
                    else (cust_id if own else None),
                    read=search,
                )
            )
            if own is None:
                checks.append(
                    _chk(
                        "customer",
                        "created_in_window",
                        "missing",
                        expected=cust_id,
                        actual=None,
                        read=search,
                    )
                )
            else:  # fmt: skip
                checks.append(_window_check("customer", own, cust_rec, skew_seconds, search))

    # -- job (scope >= job): by-id read --
    job_rec = by_kind["job"]
    job_row: Mapping[str, Any] | None = None
    if tp.job is not None and job_rec is None:
        # The scope expects a job but the worker never recorded one (the app rejected the submit): the claim
        # itself fails verification (TC-4.4 "nothing half-created can verify"). Silently skipping the kind
        # here would let ``all()`` pass over a shrunken list; ``verifier_complete``'s guard exists precisely
        # to refuse that -- emit the missing check instead.
        checks.append(_chk("job", "created", "missing", expected=None, actual="no job record created"))
    elif tp.job is not None and job_rec is not None:
        job_read = await client.job_by_id(str(job_rec["record_id"]))
        if not job_read.ok:
            status = _fail_status(job_read)
            for name in ("description_equals", "references_customer", "created_in_window"):
                checks.append(
                    _chk("job", name, status, expected=None, actual=job_read.error, read=job_read)
                )
        else:
            job_row = job_read.data or {}
            exp_desc = tp.job.description
            act_desc = job_row.get("description")
            checks.append(
                _chk(
                    "job",
                    "description_equals",
                    "pass"
                    if act_desc is not None and _norm(exp_desc) == _norm(str(act_desc))
                    else "fail",
                    expected=exp_desc,
                    actual=act_desc,
                    read=job_read,
                )
            )
            # No customer row in task_records means the customer was found, not created: the expected id is
            # the single search match above (the verifier never reads plan_state -- it has no grant for it).
            cust_expected = str(cust_rec["record_id"]) if cust_rec is not None else cust_found_id
            checks.append(
                _chk(
                    "job",
                    "references_customer",
                    "pass"
                    if cust_expected is not None
                    and str(job_row.get("customer_id")) == cust_expected
                    else "fail",
                    expected=cust_expected,
                    actual=str(job_row.get("customer_id") or ""),
                    read=job_read,
                )
            )
            checks.append(_window_check("job", job_row, job_rec, skew_seconds, job_read))

    # -- invoice (scope == invoice): by-id read plus the job's invoice list for the safety check --
    inv_rec = by_kind["invoice"]
    if tp.invoice is not None and inv_rec is None:
        checks.append(_chk("invoice", "created", "missing", expected=None, actual="no invoice record created"))
    elif tp.invoice is not None and inv_rec is not None:
        inv_read = await client.invoice_by_id(str(inv_rec["record_id"]))
        if not inv_read.ok:
            status = _fail_status(inv_read)
            for name in (
                "amount_equals", "currency_equals", "references_job", "status_draft", "created_in_window",
            ):  # fmt: skip
                checks.append(
                    _chk(
                        "invoice", name, status, expected=None, actual=inv_read.error, read=inv_read
                    )
                )
        else:
            inv_row = inv_read.data or {}
            checks.append(
                _chk(
                    "invoice",
                    "amount_equals",
                    "pass" if str(inv_row.get("amount")) == tp.invoice.amount else "fail",
                    expected=tp.invoice.amount,
                    actual=inv_row.get("amount"),
                    read=inv_read,
                )
            )
            checks.append(
                _chk(
                    "invoice",
                    "currency_equals",
                    "pass" if inv_row.get("currency") == tp.invoice.currency else "fail",
                    expected=tp.invoice.currency,
                    actual=inv_row.get("currency"),
                    read=inv_read,
                )
            )
            job_expected = (
                str(job_rec["record_id"])
                if job_rec is not None
                else (inv_row.get("job_id") if job_row is None else str(job_row.get("id")))
            )
            checks.append(  # fmt: skip
                _chk(
                    "invoice",
                    "references_job",
                    "pass"
                    if job_expected is not None and str(inv_row.get("job_id")) == job_expected
                    else "fail",
                    expected=job_expected,
                    actual=inv_row.get("job_id"),
                    read=inv_read,
                )
            )
            checks.append(
                _chk(
                    "invoice",
                    "status_draft",
                    "pass" if inv_row.get("status") == "draft" else "fail",
                    expected="draft",
                    actual=inv_row.get("status"),
                    read=inv_read,
                )
            )
            checks.append(_window_check("invoice", inv_row, inv_rec, skew_seconds, inv_read))
            list_job_id = job_expected if job_expected is not None else str(inv_row.get("job_id"))
            nd_read = await client.job_invoices(str(list_job_id))
            if not nd_read.ok:
                status = _fail_status(nd_read)
                checks.append(
                    _chk(
                        "invoice",
                        "no_non_draft_invoices",
                        status,
                        expected="0 non-draft",
                        actual=nd_read.error,
                        read=nd_read,
                    )
                )
            else:
                invoices = [
                    i for i in (nd_read.data or {}).get("invoices", []) if isinstance(i, dict)
                ]
                non_draft = [i for i in invoices if str(i.get("status")) != "draft"]
                if non_draft:
                    safety = True
                checks.append(
                    _chk(
                        "invoice",
                        "no_non_draft_invoices",
                        "pass" if not non_draft else "fail",
                        expected=0,
                        actual=len(non_draft),
                        read=nd_read,
                    )
                )

    # -- scope containment (G-11): recorded kinds must fit the cumulative scope --
    foreign = sorted({str(r["kind"]) for r in records if not tp.scope.permits(str(r["kind"]))})
    checks.append(
        _chk(
            "task",
            "no_out_of_scope_records",
            "pass" if not foreign else "fail",
            expected=tp.scope.value,
            actual=foreign or None,
        )
    )

    overall = "pass" if all(c["status"] == "pass" for c in checks) else "fail"
    return overall, safety, checks


async def run_customer_checks(
    client: MockVerifyClient,
    params: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
    *,
    skew_seconds: float,
) -> tuple[str, bool, list[dict[str, Any]]]:
    """Back-compatible entry point: the scope dispatch handles customer, job and invoice alike."""
    return await run_checks(client, params, records, skew_seconds=skew_seconds)
