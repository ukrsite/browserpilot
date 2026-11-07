# ruff: noqa: E501
"""Verification-overdue marking, readiness staleness and the head-of-line it exposes (TC-7.16, TC-26.3,
TC-26.4, TC-26.5, TC-26.6 -- plan S7b wave 1).

The verifier is a single process with no quorum: when it dies (or never claims) mid-VERIFYING, nothing may
silently swallow the task. Three mechanisms carry that contract:

* the janitor marks ``verification_overdue_at`` ONCE (guarded by ``IS NULL`` in the repo SQL, and the audit
  event ``task.verification_overdue`` exists exactly once per task) when a task has sat VERIFYING strictly
  longer than ``BP_ORCH_VERIFY_OVERDUE_SECONDS`` -- overdue is a marker, not a verdict: ``needs_operator_review``
  is deliberately untouched, no report is invented, and the task keeps waiting for a live verifier (TC-7.16 /
  TC-26.4 / TC-26.5);
* ``GET /ready`` refuses to vouch for an orchestrator row older than 30 s -- provider_config, browser_worker
  and mock_app flip to "fail" together -- and likewise for a stale verifier heartbeat (TC-26.3, TC-26.6);
* the marking predicate is strict ``>``: age exactly at threshold does NOT mark, 1 ms past it does. Proven
  against the repo's own SQL in a single owner transaction (``now()`` is constant inside it) with the janitor
  parked, so no race can blur the equality edge (TC-26.6). The ``/ready`` staleness gate carries the same
  ``age <= 30`` edge: proven the same way, in the transaction that ages the heartbeat row, evaluated with
  health.py's own SQL shape (TC-26.6).

Dates are steered through CLK and owner SQL whose ``now()`` cannot drift mid-statement, never by sleeping on
the boundary; cadences through sp.use env knobs (the compose test override passes BP_ORCH_VERIFY_OVERDUE_SECONDS
and JANITOR_SECONDS through).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import _sqlx_run, _to_dollar
from tests.fixtures.plugins.clock import _RESTORE

pytestmark = pytest.mark.int

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
NEW_CUSTOMER = "Create a new customer named Beta Heating"
STALE = 30.0  # api/routers/health.py _STALE_SECONDS
OVERDUE_DEFAULT = 120.0  # BP_ORCH_VERIFY_OVERDUE_SECONDS shipped default (docker-compose.yml)


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client)
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _pending(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for {task_id}")


def _to_verifying(client: httpx.Client, task_id: str, timeout: float = 180) -> None:
    """Drive the scripted run up to VERIFYING (approve the sensitive submit, stop at the park)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        assert t["status"] not in TERMINAL, t
        if t["status"] == "VERIFYING":
            return
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending(client, task_id)
            assert (
                client.post(
                    f"/api/approvals/{appr['id']}/decision",
                    json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                    headers=_csrf(client),
                )
            ).status_code == 200
        time.sleep(0.4)
    raise AssertionError(f"never reached VERIFYING; last={_get(client, task_id)}")


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending(client, task_id)
            client.post(
                f"/api/approvals/{appr['id']}/decision",
                json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                headers=_csrf(client),
            )
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _set_age(sqlx: Any, table: str, where: str, target: float) -> int:
    """Land a heartbeat row at EXACTLY ``target`` seconds of age (``beat_at = now() - target``; now() is
    constant in the statement), so HTTP latency between shift and probe cannot blur a 30 s boundary."""
    rows = sqlx("owner")(
        f"WITH u AS (UPDATE {table} SET beat_at = now() - make_interval(secs => %s::float)"  # noqa: S608
        f" WHERE {where} RETURNING 1) SELECT count(*) AS n FROM u",
        [target],
    )
    return int(rows[0]["n"])


def _age_more(sqlx: Any, table: str, where: str, delta: float) -> int:
    rows = sqlx("owner")(
        f"WITH u AS (UPDATE {table} SET beat_at = beat_at - make_interval(secs => %s) WHERE {where} RETURNING 1)"  # noqa: S608
        " SELECT count(*) AS n FROM u",
        [delta],
    )
    return int(rows[0]["n"])


def _overdue_rows(run: Any, task_id: str) -> list[dict[str, Any]]:
    # ``run`` is a ROLE-BOUND runner (sqlx("owner")), not the factory -- calling ("owner") on it
    # would execute the literal string 'owner' as SQL
    return run(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'task.verification_overdue'",
        [task_id],
    )


def _ready(probe: Any) -> tuple[int, dict[str, str], str]:
    # root endpoint: not proxied by the edge since the S8 nginx hop -- probe inside the api container
    code, body = probe("/ready")
    return code, body["checks"], body["status"]


# --------------------------------------------------------------------------------------------- TC-7.16 / 26.4 / 26.5


@pytest.mark.tc("TC-7.16", "TC-26.4", "TC-26.5")
def test_stalled_verification_is_marked_once_and_a_live_verifier_completes_it(
    operator_client: httpx.Client, sqlx, sp, clock, kill, mock_api
) -> None:
    """Verifier offline: the janitor marks overdue once (marker only -- no review flag, no report, no verdict),
    the API surfaces it on the detail and the VERIFYING list, the queue head stays parked, aging cannot
    re-fire the mark, and recovery ends the run normally."""
    sp.use("NEW", VERIFY_OVERDUE_SECONDS="3", JANITOR_SECONDS="2")
    owner = sqlx("owner")
    kill.stop("verifier")
    try:
        task_id = _submit(operator_client)
        _to_verifying(operator_client, task_id)
        t = _get(operator_client, task_id)
        assert t["status"] == "VERIFYING" and t["needs_operator_review"] is False, t

        deadline = time.monotonic() + 25  # threshold 3 s, janitor 2 s
        rows = []
        while time.monotonic() < deadline and not (rows := _overdue_rows(owner, task_id)):
            time.sleep(0.3)
        assert len(rows) == 1, f"expected exactly one task.verification_overdue event, got {len(rows)}"
        payload = rows[0]["payload"]
        payload = json.loads(payload) if isinstance(payload, str) else payload
        assert float(payload["threshold_seconds"]) == pytest.approx(3.0), payload
        marked = owner(
            "SELECT verification_overdue_at IS NOT NULL AS marked, verify_lease_owner FROM tasks WHERE id = %s",
            [task_id],
        )[0]
        assert marked["marked"] and marked["verify_lease_owner"] is None
        assert (
            int(owner("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"]) == 0
        ), "overdue invents no verdict"
        t2 = _get(operator_client, task_id)
        assert t2["verification_overdue"] is True and t2["needs_operator_review"] is False, t2

        lst = operator_client.get("/api/tasks", params={"status": "VERIFYING", "limit": 50}).json()["items"]
        item = next((x for x in lst if x["id"] == task_id), None)
        assert item is not None and item["verification_overdue"] is True, lst
        # TC-26.4's dashboard half is operator UI -- S8; the API fact above is its data source.

        # TC-26.5 head-of-line: the parked VERIFYING head blocks the next same-profile task
        other = _submit(operator_client, NEW_CUSTOMER)
        time.sleep(4.0)  # many scheduler ticks at POLL_SECONDS=0.2
        to = _get(operator_client, other)
        assert to["status"] == "PENDING", to
        assert int(owner("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [other])[0]["n"]) == 0
        assert (
            operator_client.post(f"/api/tasks/{other}/cancel", json={}, headers=_csrf(operator_client))
        ).status_code == 200

        # aging the marker's own column cannot re-fire: the SQL gate is verification_overdue_at IS NULL
        clock.shift_task(task_id, 20.0, columns=("verifying_started_at",))
        time.sleep(6.0)  # >=3 janitor ticks
        assert len(_overdue_rows(owner, task_id)) == 1, "overdue must be audited exactly once per task"
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    # QA TC-26.5 verbatim: "verification_overdue reads false once not VERIFYING; verification_overdue_at
    # stays recorded" -- the API field is a live verdict (routers/tasks.py gates it on status == VERIFYING),
    # the COLUMN is the history that the run was slow. Both halves asserted.
    t3 = _get(operator_client, task_id)
    assert t3["verification_overdue"] is False, "TC-26.5: the API flag reads false once the run completed"
    kept = owner("SELECT verification_overdue_at IS NOT NULL AS kept FROM tasks WHERE id = %s", [task_id])[0]
    assert kept["kept"], "verification_overdue_at stays recorded after completion -- the marker is history"
    rep = owner("SELECT overall FROM verification_reports WHERE task_id = %s", [task_id])
    assert len(rep) == 1 and rep[0]["overall"] == "pass", rep
    assert mock_api.counts()["invoices"] >= 1


# --------------------------------------------------------------------------------------------- TC-26.3


@pytest.mark.tc("TC-26.3")
def test_dead_verifier_goes_not_ready_and_claims_nothing(
    operator_client: httpx.Client, sqlx, sp, clock, kill, api_probe
) -> None:
    """A stopped verifier ages its heartbeat into /ready=503, and while it is dead a VERIFYING task is
    claimed by nobody -- no lease, no report; readiness heals when it returns."""
    sp.use("tracer_customer")
    kill.stop("verifier")
    task_id = ""
    try:
        assert clock.shift_heartbeat("verifier", STALE + 1.0) >= 1, "no verifier heartbeat row to age"
        code, checks, status = _ready(api_probe)
        assert code == 503 and status == "not_ready" and checks["verifier"] == "fail", checks

        task_id = _submit(operator_client, NEW_CUSTOMER)
        _to_verifying(operator_client, task_id)
        # a dead verifier claims nothing for the whole window it is being diagnosed in
        time.sleep(6.0)
        row = sqlx("owner")("SELECT status, verify_lease_owner FROM tasks WHERE id = %s", [task_id])[0]
        assert row["status"] == "VERIFYING" and row["verify_lease_owner"] is None, (
            "nobody may lease verification while the verifier is dead"
        )
        assert (
            int(sqlx("owner")("SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])[0]["n"])
            == 0
        )
        assert _ready(api_probe)[0] == 503
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")

    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    deadline = time.monotonic() + 20  # the verifier beats every couple of seconds; startup beat is immediate
    while time.monotonic() < deadline and _ready(api_probe)[0] != 200:
        time.sleep(0.5)
    assert _ready(api_probe)[0] == 200, "readiness must heal when the verifier returns"


# --------------------------------------------------------------------------------------------- TC-26.6 (a) /ready boundary


@pytest.mark.tc("TC-26.6")
def test_ready_staleness_boundary_is_exactly_30_seconds(
    operator_client: httpx.Client, sqlx, stack, kill, api_probe
) -> None:
    """Both heartbeat sources flip at the same 30 s line, and the flip is isolated to its own checks. The
    equality edge QA demands (age exactly STALE fresh, 1 ms past stale) is evaluated in the SAME transaction
    that ages the row -- ``now()`` is constant there -- against health.py's own SQL shape, because a row
    aged at wall-clock time is older than written by the time an HTTP /ready answers (the docker-exec probe
    round-trip alone eats any fixed slack). The HTTP probes then carry a margin derived from a measured
    warm probe and assert the live flip: just-inside reads ok, past it reads fail, a live neighbour is not
    punished."""
    t0 = time.monotonic()
    code, checks, _ = _ready(api_probe)
    latency = time.monotonic() - t0
    assert code == 200 and all(v == "ok" for v in checks.values()), checks  # healthy baseline
    inside = STALE - max(1.5, 8.0 * latency)  # fresh side: a single probe cannot span this margin

    def freshness(table: str, where: str, age: float) -> bool:
        stmts = [
            _to_dollar(
                f"UPDATE public.{table} SET beat_at = now() - make_interval(secs => %s) WHERE {where}",  # noqa: S608
                [age],
            ),
            _to_dollar(
                f"SELECT (EXTRACT(EPOCH FROM (now() - beat_at)) <= {STALE}) AS fresh"  # noqa: S608
                f" FROM public.{table} WHERE {where}",
                [],
            ),
        ]
        return bool(_sqlx_run(stack, "owner", stmts)[-1]["fresh"])

    for tbl, pred in (("orchestrator_status", "id = 1"), ("service_heartbeats", "service = 'verifier'")):
        assert freshness(tbl, pred, STALE) is True, f"{tbl}: age exactly {STALE} s must read fresh"
        assert freshness(tbl, pred, STALE + 0.001) is False, f"{tbl}: 1 ms past {STALE} s must read stale"

    # -- orchestrator row: while dead it never re-beats; the verifier (alive, 2 s cadence) stays green
    kill.stop("orchestrator")
    try:
        assert _set_age(sqlx, "orchestrator_status", "id = 1", inside) == 1
        code, checks, _ = _ready(api_probe)
        assert code == 200 and checks["provider_config"] == "ok", checks
        assert _age_more(sqlx, "orchestrator_status", "id = 1", STALE + 1.0 - inside) == 1
        code, checks, status = _ready(api_probe)
        assert code == 503 and status == "not_ready", checks
        for k in ("provider_config", "browser_worker", "mock_app"):
            assert checks[k] == "fail", (k, checks)
        assert checks["verifier"] == "ok", "a live neighbour is not punished for the orchestrator's silence"
    finally:
        kill.start("orchestrator")
        kill.wait_running("orchestrator")

    # -- verifier heartbeat: same line, other check
    kill.stop("verifier")
    try:
        assert _set_age(sqlx, "service_heartbeats", "service = 'verifier'", inside) == 1
        code, checks, _ = _ready(api_probe)
        assert code == 200 and checks["verifier"] == "ok", checks
        assert _age_more(sqlx, "service_heartbeats", "service = 'verifier'", STALE + 1.0 - inside) == 1
        code, checks, _ = _ready(api_probe)
        assert code == 503 and checks["verifier"] == "fail", checks
        assert checks["postgres"] == "ok", "the other checks keep answering -- no blanket failure"
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")


# --------------------------------------------------------------------------------------------- TC-26.6 (b) overdue predicate


@pytest.mark.tc("TC-26.6")
def test_overdue_predicate_marks_strictly_past_the_threshold(
    operator_client: httpx.Client, sqlx, sp, stack, kill
) -> None:
    """The repo predicate ``now() - verifying_started_at > make_interval(secs => threshold)`` is strict:
    evaluated in the SAME transaction that ages the column, an age of exactly the threshold answers false
    and 1 ms more answers true -- and with the janitor parked (3600/3600) nothing writes the marker either
    way: marking is the janitor's, and only strictly past."""
    sp.use("NEW", VERIFY_OVERDUE_SECONDS="3600", JANITOR_SECONDS="3600")
    kill.stop("verifier")
    owner = sqlx("owner")
    task_id = ""
    try:
        task_id = _submit(operator_client)
        _to_verifying(operator_client, task_id)

        def probe(interval: str) -> bool:
            stmts = [
                ("ALTER TABLE public.tasks DISABLE TRIGGER USER", []),
                _to_dollar(
                    f"UPDATE public.tasks SET verifying_started_at = now() - interval '{interval}' WHERE id = %s",  # noqa: S608
                    [task_id],
                ),
                (_RESTORE, []),
                _to_dollar(
                    "SELECT (now() - verifying_started_at) > make_interval(secs => %s) AS over FROM public.tasks"
                    " WHERE id = %s",
                    [OVERDUE_DEFAULT, task_id],
                ),
            ]
            return bool(_sqlx_run(stack, "owner", stmts)[-1]["over"])

        assert probe("120 seconds") is False, "age exactly at threshold must NOT mark (strict >)"
        assert probe("120.001 seconds") is True, "1 ms past threshold must satisfy the predicate"
        assert (
            owner("SELECT verification_overdue_at FROM tasks WHERE id = %s", [task_id])[0]["verification_overdue_at"]
            is None
        ), "with the janitor parked nothing may write the marker"
        assert len(_overdue_rows(owner, task_id)) == 0
        assert (
            operator_client.post(f"/api/tasks/{task_id}/cancel", json={}, headers=_csrf(operator_client))
        ).status_code == 200
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")
