# ruff: noqa: E501
"""Provider fault semantics (TC-11.7, TC-11.12, TC-11.15, TC-N.11, TC-P.29 — plan S7b; NFR-11, FR-48, FR-58, FR-66).

The recording half of the provider matrix, asserted through DB rows (``model_calls``, ``task_steps``, audit)
with the scripted provider's fault entries (SP:fault / SP:delay) and one barrier (TC-P.29):

* **timeout/transient exhaustion** (TC-11.7): three attempts inside ONE gateway call (backoff ladder 1 s then
  2 s with jitter -> the row's ``latency_ms`` carries the bound at INT), then ``FAILED/MODEL_PROVIDER_ERROR``
  with ``outcome=provider_error``, ``step_id`` NULL, ``attempts=3``; the extraction half fails PENDING->FAILED
  before the task is ever claimed (``started_at`` NULL).
* **refusal semantics** (TC-11.12): an ``end_turn`` with no action is ``plan_exhausted`` (no step, not counted);
  unparseable proposals are invalid steps counted toward the limits while the run continues; ``ProviderRefusal``
  is raised ONLY for an explicit refusal (never for max_tokens/'other' -- the adapter-level mapping is pinned
  in tests/providers/test_anthropic_adapter.py and test_openai_compat_adapter.py, incl. OpenAI
  ``content_filter``); a refusal at extraction maps to ``UNSUPPORTED_REQUEST``, empty/invalid extraction is
  retried across intake attempts and then ``INSUFFICIENT_TASK_DETAILS``.
* **fail twice then succeed** (TC-11.15): one row, ``attempts=3``, the step still runs and the task succeeds.
* **outage, 10 tasks** (TC-N.11): every task fails fast (one gateway call, ``attempts=3`` each), the queue
  drains FIFO, nothing loops.
* **late answer discarded** (TC-P.29): a proposal that lands after the task went terminal writes exactly one
  ``outcome=discarded`` row, no step and no execution (same branch covers lease loss; the janitor half is
  TC-31.10's lease_lost path).

QA fixture tags: SP:fault (11.7/11.15/N.11), SP:delay + barrier (P.29), WIRE for the stop-reason adapters
(covered by the existing WIRE rows of TC-11.1/11.10/11.11 and the unit-level mapping cited above).

Call numbering (``ScriptedProvider._calls``, one orchestrator process, tasks strictly serial -- one task at a
time per ``agent_loop.tick``): extraction = call 1, then EVERY provider call including gateway retries --
a failing next_action proposal burns 3 calls, an extraction burns 1 when it succeeds. Fault entries for
raise/barrier/emit_raw fire only on an exact ``at_call`` (the fixture contract, cf.
tests/integration/core/test_intake_params.py::...refusal...); a persistent failure therefore lists every
attempt's call number.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Fault Frontier"

LOGIN_STEPS = [
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Username"},
            "value_ref": "mock_app_username",
            "rationale": "log in",
        }
    },
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Password"},
            "value_ref": "mock_app_password",
        }
    },
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]
CUSTOMER_FORM = [
    {
        "emit": {
            "type": "navigate",
            "url": "http://mock-app:8081/app/customers/new",
            "rationale": "open new-customer form",
        }
    },
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Name"},
            "text": "Fault Frontier",
        }
    },
    {
        "emit": {
            "type": "click",
            "target": {"role": "button", "name": "Create customer"},
            "rationale": "sensitive submit",
        }
    },
]
FINISH = {"emit": {"type": "finish", "outcome": "completed", "summary": "Done."}}
EXTRACT_CUSTOMER = {
    "requested_scope": "customer",
    "customer": {"name": "Fault Frontier"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_CUSTOMER) -> str:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers=_csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, tid: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{tid}").json()


def _pending_approval(client: httpx.Client, tid: str, timeout: float = 180) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, tid)
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": tid}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            if pend:
                return pend[0]
        assert t["status"] not in TERMINAL, t
        time.sleep(0.3)
    raise AssertionError(f"never reached AWAITING_APPROVAL for {tid}")


def _approve(client: httpx.Client, appr: dict[str, Any]) -> httpx.Response:
    return client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )


def _drive(client: httpx.Client, tid: str, timeout: float = 420) -> dict[str, Any]:
    """Poll to terminal, approving anything pending on the way."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, tid)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            assert _approve(client, _pending_approval(client, tid, timeout=30)).status_code == 200
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, tid)}")


def _calls(sqlx: Any, tid: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT purpose, outcome, step_id, attempts, error_class, latency_ms FROM model_calls "
        "WHERE task_id = %s ORDER BY created_at, id",
        [tid],
    )


def _step_count(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [tid])[0]["n"]
    )


def _invalid_count(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
            [tid],
        )[0]["n"]
    )


def _rejections(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")(
            "SELECT coalesce(metrics ->> 'validation_rejections', '0') AS n FROM tasks WHERE id = %s",
            [tid],
        )[0]["n"]
    )


def _dispatched(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")(
            # the system open_login_page dispatch (agent_loop._initial_snapshot) is not a model action: never counted
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched' "
            "AND payload ->> 'system' IS NULL",
            [tid],
        )[0]["n"]
    )


def _wait_db(sqlx: Any, tid: str, status: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [tid])
        if rows and rows[0]["status"] == status:
            return
        time.sleep(0.2)
    raise AssertionError(f"task {tid} never reached {status} in the DB")


def _wait_call_outcome(sqlx: Any, tid: str, outcome: str, timeout: float = 60) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = [c for c in _calls(sqlx, tid) if c["outcome"] == outcome]
        if rows:
            return rows[-1]
        time.sleep(0.2)
    raise AssertionError(
        f"no model_calls row with outcome={outcome!r} for {tid}: {_calls(sqlx, tid)}"
    )


# ------------------------------------------------------------------------------------------- TC-11.7


@pytest.mark.flt
@pytest.mark.tc("TC-11.7")
def test_next_action_transient_timeout_fails_after_three_attempts(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """Every next_action call times out (transient): ONE gateway call of 3 attempts with the 1 s + 2 s backoff
    ladder visible in latency_ms, FAILED/MODEL_PROVIDER_ERROR, no step row anywhere (TC-8.9(1) shape,
    recording half asserted here)."""
    sp.custom(
        {
            "name": "t-117a",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"raise": "ProviderTransientError", "at_call": n} for n in (2, 3, 4)],
        },
        name="tc117a",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", t
    rows = _calls(sqlx, tid)
    assert [r["purpose"] for r in rows] == ["param_extraction", "next_action"], rows
    fail = rows[1]
    assert fail["outcome"] == "provider_error" and fail["step_id"] is None
    assert fail["attempts"] == 3 and fail["error_class"] == "ProviderTransientError"
    # the ladder sleeps at least 1*0.75 + 2*0.75 = 2.25 s inside the call; the wall may only exceed it by overhead
    assert 2000 <= int(fail["latency_ms"]) <= 6500, (
        fail
    )  # ladder minimum 2.25 s, ceiling 3.75 s + overhead
    assert _step_count(sqlx, tid) == 0 and _dispatched(sqlx, tid) == 0


@pytest.mark.flt
@pytest.mark.tc("TC-11.7")
def test_extraction_timeout_fails_pending_task_without_claim(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """The timeout rides the EXTRACTION call: PENDING->FAILED directly (never claimed, started_at NULL),
    one gateway call, attempts=3 (QA: "extraction: PENDING->FAILED")."""
    sp.custom(
        {
            "name": "t-117b",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"raise": "ProviderTransientError", "at_call": n} for n in (1, 2, 3)],
        },
        name="tc117b",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", t
    assert t["step_count"] == 0
    rows = _calls(sqlx, tid)
    assert len(rows) == 1 and rows[0]["purpose"] == "param_extraction"
    assert (
        rows[0]["outcome"] == "provider_error"
        and rows[0]["attempts"] == 3
        and rows[0]["step_id"] is None
    )
    assert sqlx("owner")("SELECT started_at IS NULL AS unclaimed FROM tasks WHERE id = %s", [tid])[
        0
    ]["unclaimed"]


# ------------------------------------------------------------------------------------------ TC-11.12


@pytest.mark.tc("TC-11.12")
def test_end_turn_without_action_records_plan_exhausted_not_counted(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """(a) An end_turn with no action (script exhausted): FAILED/PLAN_EXHAUSTED, the row says
    outcome=plan_exhausted, step_id NULL, and NOTHING is counted as an invalid proposal. (OpenAI ``stop`` ->
    end_turn and Anthropic ``end_turn`` pass through unchanged -- adapter-pinned in tests/providers.)"""
    sp.custom({"name": "t-1112a", "extract_params": EXTRACT_CUSTOMER, "steps": []}, name="tc1112a")
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "PLAN_EXHAUSTED", t
    rows = [c for c in _calls(sqlx, tid) if c["purpose"] == "next_action"]
    assert len(rows) == 1 and rows[0]["outcome"] == "plan_exhausted" and rows[0]["step_id"] is None
    assert (
        _invalid_count(sqlx, tid) == 0
        and _rejections(sqlx, tid) == 0
        and _step_count(sqlx, tid) == 0
    )


@pytest.mark.tc("TC-11.12")
def test_unparseable_proposal_counted_as_invalid_step_run_continues(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """(b) A stop 'other' raw-text answer is UNPARSEABLE, not a refusal and not a provider error: it is written
    as one invalid step counted in metrics, the very next call proposes the real step and the run finishes.
    ('length'/max_tokens is the same unparseable lane -- not producible by the scripted provider, adapter-pinned
    in tests/providers/test_anthropic_adapter.py::test_max_tokens_maps_to_length.)"""
    sp.custom(
        {
            "name": "t-1112b",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"at_call": 2, "emit_raw": "I am unable to produce an action here."}],
        },
        name="tc1112b",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "SUCCEEDED", t
    assert _invalid_count(sqlx, tid) == 1, "the unparseable proposal is exactly one invalid step"
    assert _rejections(sqlx, tid) >= 1
    rows = [c for c in _calls(sqlx, tid) if c["purpose"] == "next_action"]
    assert len(rows) == 8 and all(r["outcome"] != "provider_error" for r in rows), (
        rows
    )  # 7 steps + 1 invalid
    assert rows[0]["step_id"] is not None  # invalid steps are still real step rows


@pytest.mark.tc("TC-11.12")
def test_explicit_refusal_is_the_only_unretried_provider_error(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """(b2) An explicit ProviderRefusal on a proposal: no retry (attempts=1), no loop -- recorded like any
    provider error (the loop's policy), FAILED/MODEL_PROVIDER_ERROR. The 'only for explicit refusals' clause
    lives at adapter level (stop 'refusal' raises; 'max_tokens'/'other' return responses, never raises --
    tests/providers/test_anthropic_adapter.py)."""
    sp.custom(
        {
            "name": "t-1112c",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"raise": "ProviderRefusal", "at_call": 2}],
        },
        name="tc1112c",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", t
    rows = [c for c in _calls(sqlx, tid) if c["purpose"] == "next_action"]
    assert len(rows) == 1 and rows[0]["outcome"] == "provider_error" and rows[0]["attempts"] == 1
    assert rows[0]["error_class"] == "ProviderRefusal" and rows[0]["step_id"] is None


@pytest.mark.tc("TC-11.12")
def test_extraction_refusal_maps_unsupported_request(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """(c) Refusal at extraction -> UNSUPPORTED_REQUEST (not MODEL_PROVIDER_ERROR), one attempt, from PENDING."""
    sp.custom(
        {
            "name": "t-1112d",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"raise": "ProviderRefusal", "at_call": 1}],
        },
        name="tc1112d",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "UNSUPPORTED_REQUEST", t
    rows = _calls(sqlx, tid)
    assert len(rows) == 1 and rows[0]["outcome"] == "provider_error" and rows[0]["attempts"] == 1
    assert rows[0]["error_class"] == "ProviderRefusal" and rows[0]["step_id"] is None


@pytest.mark.tc("TC-11.12")
def test_extraction_empty_is_retried_then_insufficient_details(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """(c) An extraction that answers with nothing parses as malformed: the intake re-queues up to
    INTAKE_MAX_ATTEMPTS (3), recording one ``extraction`` row per attempt, then FAILED/INSUFFICIENT_TASK_DETAILS."""
    sp.custom(
        {
            "name": "t-1112e",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"emit_raw": "", "at_call": n} for n in (1, 2, 3)],
        },
        name="tc1112e",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "FAILED" and t["failure_reason"] == "INSUFFICIENT_TASK_DETAILS", t
    rows = _calls(sqlx, tid)
    assert len(rows) == 3 and all(
        r["outcome"] == "extraction" and r["attempts"] == 1 for r in rows
    ), rows
    assert all(r["step_id"] is None for r in rows) and t["step_count"] == 0


# ------------------------------------------------------------------------------------------ TC-11.15


@pytest.mark.flt
@pytest.mark.tc("TC-11.15")
def test_fail_twice_then_succeed_records_three_attempts(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """Two transient faults on the FIRST proposal only (at_call 2, 3): the gateway call spends exactly 3
    attempts and lands the step; the run continues to SUCCEEDED (audit's model.called carries attempts=3)."""
    sp.custom(
        {
            "name": "t-1115",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [
                {"at_call": 2, "raise": "ProviderTransientError"},
                {"at_call": 3, "raise": "ProviderTransientError"},
            ],
        },
        name="tc1115",
    )
    tid = _submit(operator_client)
    t = _drive(operator_client, tid)
    assert t["status"] == "SUCCEEDED", t
    rows = [c for c in _calls(sqlx, tid) if c["purpose"] == "next_action"]
    assert len(rows) == 7, rows
    assert rows[0]["attempts"] == 3 and rows[0]["outcome"] == "step", rows[0]
    assert all(r["attempts"] == 1 for r in rows[1:])
    audit = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'model.called' "
        "AND payload ->> 'purpose' = 'next_action' ORDER BY seq",
        [tid],
    )
    assert int(audit[0]["payload"]["attempts"]) == 3, audit[0]


# ------------------------------------------------------------------------------------------- TC-N.11


@pytest.mark.flt
@pytest.mark.tc("TC-N.11")
def test_provider_outage_ten_tasks_fail_fast_without_starvation(
    operator_client: httpx.Client, sqlx, sp
) -> None:
    """A sustained outage (every next_action call transient): 10 tasks each burn exactly ONE gateway call
    (3 attempts, bounded backoff) and reach FAILED/MODEL_PROVIDER_ERROR -- no task loops, the queue drains
    FIFO and nothing starves."""
    # serial one-task-at-a-time processing: task k burns calls 4k+1 (extraction) then 4k+2..4k+4 (the 3 attempts
    # of its single failing proposal) -- every proposal call of every task is faulted, every extraction is not.
    sp.custom(
        {
            "name": "t-n11",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            # the outage must cover EVERY proposal call, not a global call-number ladder: the scheduler
            # runs the 10 tasks concurrently, so per-task numbering only holds serially (SP:outage).
            "faults": [{"raise": "ProviderTransientError", "purpose": "next_action"}],
        },
        name="tcn11",
    )
    tids = [
        _submit(operator_client, f"Create a new customer named Outage {i:02d}") for i in range(10)
    ]
    t0 = time.monotonic()
    deadline = t0 + 240.0
    while time.monotonic() < deadline:
        if all(_get(operator_client, tid)["status"] in TERMINAL for tid in tids):
            break
        time.sleep(0.5)
    finals = [_get(operator_client, tid) for tid in tids]
    for tid, t in zip(tids, finals, strict=True):
        assert t["status"] == "FAILED" and t["failure_reason"] == "MODEL_PROVIDER_ERROR", (tid, t)
        rows = _calls(sqlx, tid)
        assert (
            len(rows) == 2 and rows[1]["outcome"] == "provider_error" and rows[1]["attempts"] == 3
        ), rows
        assert _step_count(sqlx, tid) == 0
    assert time.monotonic() - t0 <= 240.0, "the outage must fail fast, not loop"
    order = sqlx("owner")(
        # asyncpg binds a uuid[] parameter from a Python LIST -- a "{a,b}" string is not an iterable of
        # uuids for the driver and dies with SQLSTATE 22000 before the query even runs
        "SELECT id::text AS tid FROM tasks WHERE id = ANY(%s::uuid[]) ORDER BY started_at",
        [tids],
    )
    assert [r["tid"] for r in order] == tids, "FIFO drain -- the queue never starved a task"


# ------------------------------------------------------------------------------------------ TC-P.29


@pytest.mark.flt
@pytest.mark.tc("TC-P.29")
def test_proposal_landing_after_cancel_is_discarded(
    operator_client: httpx.Client, sqlx, sp, barriers
) -> None:
    """The answer to call #2 (the FIRST proposal) arrives while the task is already CANCELLED: exactly one
    ``discarded`` row, no step, no execution. The same branch serves lease loss (status != RUNNING is the
    single check); the janitor's lease_lost half is TC-31.10's."""
    name = "p29-propose"
    barriers.reset(name)
    sp.custom(
        {
            "name": "t-p29",
            "extract_params": EXTRACT_CUSTOMER,
            "steps": [*LOGIN_STEPS, *CUSTOMER_FORM, FINISH],
            "faults": [{"at_call": 2, "barrier": name}],
        },
        name="tcp29",
    )
    tid = _submit(operator_client)
    barriers.wait(name, timeout=120)
    _wait_db(sqlx, tid, "RUNNING")
    assert _cancel_status(operator_client, tid) == "CANCELLED"
    barriers.go(name)
    row = _wait_call_outcome(sqlx, tid, "discarded", timeout=60)
    assert row["purpose"] == "next_action" and row["step_id"] is None, row
    # nothing else after: one next_action row only, zero steps, zero dispatches
    rows = [c for c in _calls(sqlx, tid) if c["purpose"] == "next_action"]
    assert len(rows) == 1 and rows[0]["outcome"] == "discarded", rows
    assert _step_count(sqlx, tid) == 0 and _dispatched(sqlx, tid) == 0
    assert _get(operator_client, tid)["status"] == "CANCELLED"


def _cancel_status(client: httpx.Client, tid: str) -> str:
    r = client.post(f"/api/tasks/{tid}/cancel", json={}, headers=_csrf(client))
    assert r.status_code == 200, r.text
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if (s := _get(client, tid)["status"]) in TERMINAL:
            return s
        time.sleep(0.2)
    raise AssertionError(f"cancel never took: {_get(client, tid)}")
