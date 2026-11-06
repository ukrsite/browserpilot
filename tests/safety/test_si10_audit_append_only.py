# ruff: noqa: E501
"""TC-I.10 / TC-14.10 -- cancellation racing completion: the audit trail stays append-only and records ONE terminal edge.

TC-I.10 is QA's aggregate row and names this file; the tag also sits on its member tests in-stack
(st26 TC-13.3, audit_log TC-13.5) and in tests/db (13.6/13.7/25.12, S2's, outside this run's selection).

QA 14.10 (plan S7b wave 1, honest-home note: the wave was consolidated into the five safety files; the
arbitration itself is a database-guard property, so it lives with the append-only audit assertions).
Both interleavings of ``cancel`` vs ``verifier_complete`` are driven in the order a real race could commit
them -- first-come wins the row lock, the loser's write is refused or matches zero rows -- and in either
order the task ends with exactly one terminal ``task.state_changed`` event and its status stays whatever
the winner wrote. Direct ``audit_events`` UPDATE/DELETE by every application role is refused outright
(the append-only floor the trail assertion rests on).

Runs on the standalone ROLE:* database (the db_roles fixture stack, same pattern as tests/safety/test_st17),
no compose services needed for these assertions.
"""

from __future__ import annotations

import json

import pytest

pytestmark = [pytest.mark.db, pytest.mark.sec]


def _terminal_edges(SQLX, task_id) -> int:  # noqa: N803
    rows = SQLX.run(
        "bp_owner",
        "SELECT payload FROM audit_events WHERE task_id = $1 AND event_type = 'task.state_changed'",
        task_id,
    )
    n = 0
    for r in rows:
        p = r["payload"]
        p = p if isinstance(p, dict) else json.loads(p)
        if p.get("to") in ("SUCCEEDED", "FAILED", "CANCELLED"):
            n += 1
    return n


@pytest.mark.tc("TC-14.10", "TC-I.10")
def test_cancel_vs_completion_arbitration_keeps_one_terminal_edge(scn, SQLX, bp_api, bp_orch, bp_verifier):
    # -- the append-only floor: nobody but the definer path may rewrite the trail ----------------------
    for conn in (bp_api, bp_orch, bp_verifier):
        assert conn.attempt("UPDATE audit_events SET event_type = 'task.created' WHERE task_id = $1", scn.task().id) == "42501"
        assert conn.attempt("DELETE FROM audit_events") == "42501"

    # -- interleaving (a): verifier completes first, the cancellation loses ---------------------------
    t = scn.task(state="VERIFYING")
    before = SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1", t.id)
    assert t.complete("pass") is True
    st = SQLX.sqlstate(
        "bp_api", "UPDATE tasks SET status = 'CANCELLED', cancel_reason = 'lost race' WHERE id = $1", t.id
    )
    assert st in (None, "23514") or SQLX.val("bp_api", "SELECT status FROM tasks WHERE id = $1", t.id) == "SUCCEEDED"
    assert SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t.id) == "SUCCEEDED"
    assert _terminal_edges(SQLX, t.id) == 1, "exactly one terminal state_changed edge"
    assert int(SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1", t.id)) > before

    # -- interleaving (b): the cancellation lands first, completion is refused ------------------------
    t2 = scn.task(state="VERIFYING")
    t2.to_cancelled()
    assert t2.status == "CANCELLED"
    try:
        completed = t2.complete("pass")
    except Exception:  # noqa: BLE001 -- verifier_complete may raise on a terminal task; either shape loses the race
        completed = False
    assert completed is not True
    assert SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t2.id) == "CANCELLED"
    assert _terminal_edges(SQLX, t2.id) == 1, "the loser adds no second terminal edge"
    assert int(
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM verification_reports WHERE task_id = $1",
            t2.id,
        )
    ) == 0, "a cancelled task gets no verification report"
