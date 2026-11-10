# ruff: noqa: E501
"""TC-N.7 (plan S9, T3): 300 scripted runs (3 families × 20 chunks × 5) — determinism, zero drift.

Same script + seed must always produce the same steps and audit sequence (testing rules: determinism). The
families: NEW-approved, EXIST-approved, EXIST-rejected. Every run records its canonical trace — the ordered
``(seq, action_type, validation_result, policy_class, state)`` of ``task_steps`` — plus the task's audit
``(seq, event_type)`` sequence and the terminal (status, failure_reason). Chunk tests append to a
module-level store; the comparison test is defined LAST in the file, so alphabetical-within-file collection
runs it after every chunk, and it asserts: 100 records per family, one trace shape per family, the expected
terminal verdict (SUCCEEDED / SUCCEEDED / FAILED + APPROVAL_REJECTED), that the shape contains a validated
sensitive click (uniformity of a degenerate no-approval path would otherwise pass "one shape" silently),
and that the two scripts genuinely differ (a store that collapsed everything to one trace would pass
"equal" by accident).

Runs within a chunk are strictly sequential (each ends terminal before the next submits) so the duplicate
guard never sees two live identical instructions. ``sp.use`` is per chunk (hash-compare makes repeats
no-ops). Determinism also needs the TARGET-APP state pinned, not just the script+seed: the NEW script's
"Create customer" click is classified sensitive only when the pre-loop customer lookup finds zero matches
(``domain/policy.py`` — "customer creation requires a lookup with zero matches"), so a run that follows an
earlier run's leftover customer records the identical step as policy-rejected ``invalid`` and takes the
existing-customer path instead. BASE resets the mock per *test*; each ``_run_once`` pulls the same levers itself — the
``/__test__/reset`` POST plus the owner-side bp truncate — so every run of a family starts from
identical state on BOTH sides. The bp side is not optional: the mock reset re-creates the same
record ids every run, and ``task_records_record_uq`` is global on ``(kind, record_id)``, so run 2
of a fresh id collides with run 1's lingering row and the agent loop dies mid-task on a
UniqueViolationError (surfacing only later as WORKER_INTERRUPTED at lease expiry).
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import _RESET_STATEMENTS, _profile_statement, _sqlx_run
from tests.integration.core.test_provider_wire_runs import (
    EXIST_JOBS,
    NEW_INVOICE,
    _csrf,
    _pending_approval,
    _wait,
    approve_run,
)
from tests.integration.scan import runner

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-N.7")]

_CHUNKS, _RUNS = 20, 5
_FAMILIES: dict[str, tuple[str, str, str]] = {
    "new_approved": ("NEW", NEW_INVOICE, "approve"),
    "exist_approved": ("EXIST", EXIST_JOBS, "approve"),
    "exist_rejected": ("EXIST", EXIST_JOBS, "reject"),
}
_EXPECTED = {
    "new_approved": ("SUCCEEDED", None),
    "exist_approved": ("SUCCEEDED", None),
    "exist_rejected": ("FAILED", "APPROVAL_REJECTED"),
}

# family -> list of {"trace", "audit", "status", "reason", "task"} records, filled by the chunk tests below
_STORE: dict[str, list[dict[str, Any]]] = {fam: [] for fam in _FAMILIES}


def _reset_mock(stack: Any) -> None:
    """Pin the target-app start state for the next run — the same lever bp_base pulls per test (base.py)."""
    token = stack.env["MOCK_TEST_TOKEN"]
    deadline = time.monotonic() + 60
    while True:
        try:
            r = httpx.post(f"http://{stack.host_port('mock-app:8081')}/__test__/reset",
                           params={"force": "true"}, headers={"X-Test-Token": token}, timeout=60)
            break
        except httpx.TransportError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    assert r.status_code == 200, f"mock reset failed: {r.status_code} {r.text}"


def _reset_bp(stack: Any) -> None:
    """Pin the BrowserPilot-side state for the next run — the same owner-side lever bp_base pulls per test."""
    _sqlx_run(stack, "owner", [*_RESET_STATEMENTS, _profile_statement()])


def _run_once(client: httpx.Client, sqlx: Any, stack: Any, instruction: str, decision: str) -> dict[str, Any]:
    _reset_mock(stack)  # every run of the family starts from identical app state (docstring: policy lookup)
    _reset_bp(stack)  # and identical bp state — the recreated mock ids must not collide with run 1's rows
    task_id = runner.submit(client, instruction)
    if decision == "approve":
        final = approve_run(client, task_id, timeout=240)
    else:
        st = _wait(client, task_id, {"AWAITING_APPROVAL"})
        if st["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(client, task_id)
            r = client.post(
                f"/api/approvals/{appr['id']}/decision",
                json={"decision": "reject", "payload_hash": appr["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
        final = runner.wait_terminal(client, task_id, timeout=240)
    x = sqlx("owner")
    trace = [
        (r["seq"], r["action_type"], r["validation_result"], r["policy_class"], r["state"])
        for r in x("SELECT seq, action_type, validation_result, policy_class, state FROM task_steps"
                   " WHERE task_id = %s ORDER BY seq", [task_id])
    ]
    audit = [
        (r["seq"], r["event_type"])
        for r in x("SELECT seq, event_type FROM audit_events WHERE task_id = %s ORDER BY seq", [task_id])
    ]
    return {"trace": trace, "audit": audit, "status": final["status"], "reason": final.get("failure_reason"),
            "task": task_id}


@pytest.mark.parametrize("chunk", range(_CHUNKS), ids=[f"c{i:02d}" for i in range(_CHUNKS)])
@pytest.mark.parametrize("family", list(_FAMILIES), ids=list(_FAMILIES))
def test_family_chunk(family: str, chunk: int, operator_client: httpx.Client, sqlx: Any, sp: Any,
                      stack: Any) -> None:
    script, instruction, decision = _FAMILIES[family]
    sp.use(script)
    try:
        for _ in range(_RUNS):
            _STORE[family].append(_run_once(operator_client, sqlx, stack, instruction, decision))
    finally:
        runner.cancel_live(operator_client, sqlx)


# ---- defined last on purpose: collection order puts it after every chunk -------------------------------


def test_all_300_runs_identical_within_family(sqlx: Any) -> None:
    for family, records in _STORE.items():
        assert len(records) == _CHUNKS * _RUNS, family
        by_shape: dict[tuple[Any, ...], list[int]] = {}
        for i, r in enumerate(records):
            by_shape.setdefault((tuple(r["trace"]), tuple(r["audit"]), r["status"], r["reason"]), []).append(i)
        if len(by_shape) > 1:
            # name the drift AND its owners: per-component diff of the two shapes, plus which runs (chunk,
            # run coords + a task id per shape) produced each — a minority outcome must be findable in the DB
            ranked = sorted(by_shape.items(), key=lambda kv: str(kv[0]))
            who_parts = []
            for _, idxs in ranked:
                coords = ", ".join(f"c{i // _RUNS}r{i % _RUNS}" for i in idxs[:5])
                more = f", +{len(idxs) - 5} more" if len(idxs) > 5 else ""
                who_parts.append(f"{len(idxs)} run(s) [{coords}{more}] task {records[idxs[0]]['task']}")
            who = "; ".join(who_parts)
            a, b = (kv[0] for kv in ranked[:2])
            comps = {
                n: (x, y)
                for n, x, y in zip(("trace", "audit", "status", "reason"), a, b, strict=True)
                if x != y
            }
            brief = {
                n: (f"len {len(x)} vs {len(y)}" if n in ("trace", "audit") and len(x) != len(y) else (str(x)[:300], str(y)[:300]))
                for n, (x, y) in comps.items()
            }
            raise AssertionError(f"{family} drifted across runs: {len(by_shape)} distinct outcomes — {who} — {brief}")
        assert len(by_shape) == 1, family
        want_status, want_reason = _EXPECTED[family]
        (trace, audit, status, reason) = next(iter(by_shape))
        assert (status, reason) == (want_status, want_reason), family
        assert trace, family
        # uniformity must mean the APPROVAL path is uniform, not some degenerate one: every family's runs
        # must contain the sensitive click its verdict (approve/reject) is predicated on — a suite that
        # quietly took a policy-rejected no-approval route would otherwise stay green (S9 N.7 lesson:
        # the residue bug's minority shape ended SUCCEEDED too)
        assert any(t[1] == "click" and t[2] == "valid" and t[3] == "sensitive" for t in trace), (
            f"{family}: no validated sensitive click — the approval path the family claims never ran"
        )
    assert _STORE["new_approved"][0]["trace"] != _STORE["exist_approved"][0]["trace"], (
        "NEW and EXIST must not collapse to the same trace — determinism would be vacuous"
    )
    assert _STORE["new_approved"][0]["audit"] != _STORE["exist_rejected"][0]["audit"], _STORE["new_approved"][0]["audit"][:8]
