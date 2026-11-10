# ruff: noqa: E501
"""TC-N.12 (plan S9, T3): the approval window in real time — decide at 25:00 and 29:00 of a 30-minute
window, let the third expire at 30:00 + ε; nothing about the wait may reclaim the run.

The three legs run SEQUENTIALLY in one test (it must be ONE test: the bp_base fixture behind every
client/sqlx consumer TRUNCATEs tasks between tests, so a leg cannot span a test boundary). They cannot
be concurrent: the profile guard ``tasks_one_active_per_profile`` (migration 0003) admits exactly one
active task (RUNNING / AWAITING_APPROVAL / VERIFYING) per profile, so B is only claimed after A finishes
and C after B — each task's window starts when ITS approval row is created, which the fraction-based
deadlines below read per leg. Every deadline is expressed as a FRACTION of that window
(``expires_at - requested_at``), so the same file holds on the 1800 s release default and the
60 s nightly-scaled variant (``BP_API_APPROVAL_TIMEOUT_SECONDS=60`` set by the nightly workflow) without
a single constant change. The mark loops poll on a 0.5 s step because at 60 s scale the 1/30 fraction
leaves a 2 s margin. All waiting is DB-clock polling — the testing rules' only sanctioned pattern; the
HTTP keep-alive (a GET every ~60 s inside each poll loop) proves the operator session survives the
window's idle path.

What the legs prove, per QA: a decision near the end of the window still runs to ``SUCCEEDED`` (the 600 s
run wall-clock limit never counts approval wait, and the worker browser context of an AWAITING task is not
reclaimed), and an undecided approval is expired by the orchestrator's ``approval_expire`` path into
``FAILED``/``APPROVAL_EXPIRED`` with the approval row ``expired`` — never left pending.

The scripted plan submits TWO sensitive actions (customer, then job), each opening a fresh window. The
deciding legs therefore hold their edge decision on the FIRST approval and settle every LATER one promptly
through ``approve_run`` — an undrained later approval expires exactly the way leg C's does, and release-leg
evidence (a DB dump of an ``APPROVAL_EXPIRED`` run whose only undecided row was the second one) is why this
file must drain rather than only decide once.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from tests.integration.core.test_provider_wire_runs import (
    NEW_INVOICE,
    TERMINAL,
    _csrf,
    _get,
    _pending_approval,
    _wait,
    approve_run,
)
from tests.integration.scan import runner

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-N.12")]

_DUE_SQL = (
    "SELECT now() >= (a.expires_at - EXTRACT(EPOCH FROM (a.expires_at - a.requested_at)) * %s * interval '1 second')"
    " AS due, a.status FROM approvals a WHERE a.task_id = %s AND a.status = 'pending' ORDER BY a.requested_at LIMIT 1"
)
_WINDOW_SQL = (
    "SELECT extract(epoch from (expires_at - requested_at)) AS s FROM approvals"
    " WHERE task_id = %s AND status = 'pending' ORDER BY requested_at LIMIT 1"
)


def _window(x: Any, tid: str) -> float:
    rows = x(_WINDOW_SQL, [tid])
    assert rows, f"no pending approval window to read for task {tid}"
    w = float(rows[0]["s"])
    assert w > 10, w
    return w


def _wait_until_fraction(client: httpx.Client, x: Any, tid: str, remaining: float) -> None:
    """DB-clock poll until ``now()`` passes ``expires_at - remaining * window``; keeps the session alive."""
    end = time.monotonic() + _window(x, tid) + 60
    n = 0
    while time.monotonic() < end:
        rows = x(_DUE_SQL, [remaining, tid])
        assert rows, f"task {tid} left AWAITING_APPROVAL early (approval no longer pending)"
        if rows[0]["due"]:
            return
        assert rows[0]["status"] == "pending", rows
        if n % 120 == 0:  # ~ once a minute: authenticated keep-alive
            assert client.get(f"/api/tasks/{tid}").status_code == 200
        time.sleep(0.5)
        n += 1
    raise AssertionError(f"never reached the remaining={remaining:.4f} fraction of the window for {tid}")


def _decide(client: httpx.Client, tid: str) -> None:
    appr = _pending_approval(client, tid)
    r = client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": "approve", "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )
    assert r.status_code == 200, r.text


def test_approval_window_decide_and_expire(operator_client: httpx.Client, sp: Any, sqlx: Any) -> None:
    sp.use("NEW")
    x = sqlx("owner")

    def to_awaiting(tag: str) -> str:
        # the profile guard serializes: submitted only once the previous leg's task is terminal,
        # so this wait can never be a queue-drain wait behind a parked sibling
        tid = runner.submit(operator_client, f"{NEW_INVOICE} (window {tag})")
        assert _wait(operator_client, tid, {"AWAITING_APPROVAL"})["status"] == "AWAITING_APPROVAL", tid
        return tid

    try:
        # A: decide with 1/6 of its own window left (25:00 of a 30-minute one), then settle the plan's
        # later sensitive submit promptly; approve_run polls to a terminal status (full row on failure)
        tid_a = to_awaiting("A")
        _wait_until_fraction(operator_client, x, tid_a, 1 / 6)
        _decide(operator_client, tid_a)
        done_a = approve_run(operator_client, tid_a, timeout=1200)
        assert done_a["status"] == "SUCCEEDED", done_a  # full row: failure_reason included
        # B: decide at 29:00 (1/30 left) — timed off B's own approval clock, started at claim time
        tid_b = to_awaiting("B")
        _wait_until_fraction(operator_client, x, tid_b, 1 / 30)
        _decide(operator_client, tid_b)
        done_b = approve_run(operator_client, tid_b, timeout=1200)
        assert done_b["status"] == "SUCCEEDED", done_b  # full row: failure_reason included
        # C: undecided — expired by the approval_expire path into FAILED/APPROVAL_EXPIRED
        tid_c = to_awaiting("C")
        final = None
        end = time.monotonic() + _window(x, tid_c) + 600  # + sweep margin
        while time.monotonic() < end:
            st = _get(operator_client, tid_c)  # every iteration is also the authenticated keep-alive
            if st["status"] in TERMINAL:
                final = st
                break
            time.sleep(1)
        assert final is not None, "the third task never reached a terminal state after the window"
        assert final["status"] == "FAILED" and final["failure_reason"] == "APPROVAL_EXPIRED", final
        rows = x("SELECT status FROM approvals WHERE task_id = %s AND status = 'expired'", [tid_c])
        assert rows, "no approval row landed in 'expired'"
        pend = x("SELECT count(*) AS n FROM approvals WHERE task_id = %s AND status = 'pending'", [tid_c])[0]["n"]
        assert pend == 0, pend
    finally:
        runner.cancel_live(operator_client, sqlx)  # cancel_live wants the factory: it calls sqlx("owner") itself
