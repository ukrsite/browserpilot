# ruff: noqa: E501
"""State machine and failure-code matrix (QA section 7.1, TC-M.1..M.6, TC-25.16, TC-D.10, TC-D.11, TC-25.14)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.db import state_matrix as sm
from tests.fixtures.plugins.db_roles import PASS_CHECK

pytestmark = pytest.mark.db

ROOT = Path(__file__).resolve().parents[2]


def _events(x, task, etype="task.state_changed"):
    return x.run("bp_owner", "SELECT actor, payload FROM audit_events WHERE task_id = $1 AND event_type = $2::audit_event_type ORDER BY seq", task.id, etype)


@pytest.mark.tc("TC-M.1")
def test_each_of_the_13_legal_edges_through_its_legitimate_actor(scn, SQLX):
    x = SQLX
    done: list[tuple[str, str]] = []

    def edge(src, dst):
        done.append((src, dst))

    # PENDING -> RUNNING (bp_orch claim): started_at set
    t = scn.task()
    assert t.row()["started_at"] is None
    t.to_running()
    r = t.row()
    assert r["status"] == "RUNNING" and r["started_at"] is not None and r["finished_at"] is None
    assert any(e["payload"]["to"] == "RUNNING" for e in _events(x, t))
    edge("PENDING", "RUNNING")
    # PENDING -> FAILED (bp_orch)
    t = scn.task()
    x.tx_as("bp_orch", [("UPDATE tasks SET status = 'FAILED', failure_reason = 'INSUFFICIENT_TASK_DETAILS' WHERE id = $1", (t.id,)),
                        t._audit_state("PENDING", "FAILED", "INSUFFICIENT_TASK_DETAILS")])
    assert t.status == "FAILED" and t.row()["finished_at"] is not None
    edge("PENDING", "FAILED")
    # PENDING -> CANCELLED (bp_api)
    t = scn.task()
    x.tx_as("bp_api", [("UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", (t.id,)),
                       ("SELECT audit_append($1, $1, NULL, 'user', 'task.state_changed', $2::jsonb, $3)", (t.id, {"from": "PENDING", "to": "CANCELLED", "reason_code": None, "trigger": "cancel"}, t.user.id))])
    assert t.status == "CANCELLED" and t.row()["finished_at"] is not None
    edge("PENDING", "CANCELLED")
    # RUNNING -> AWAITING_APPROVAL (bp_orch, approval inserted first)
    t = scn.task(state="RUNNING").to_awaiting()
    assert t.status == "AWAITING_APPROVAL"
    edge("RUNNING", "AWAITING_APPROVAL")
    # RUNNING -> VERIFYING (bp_orch): verifying_started_at set by the guard
    t = scn.task(state="RUNNING")
    assert t.row()["verifying_started_at"] is None
    t.to_verifying()
    assert t.status == "VERIFYING" and t.row()["verifying_started_at"] is not None
    edge("RUNNING", "VERIFYING")
    # RUNNING -> FAILED (bp_orch)
    t = scn.task(state="RUNNING").to_failed("LOGIN_FAILED")
    assert t.status == "FAILED" and t.row()["finished_at"] is not None
    edge("RUNNING", "FAILED")
    # RUNNING -> CANCELLED (bp_api)
    t = scn.task(state="RUNNING")
    t.to_cancelled()
    assert t.status == "CANCELLED"
    edge("RUNNING", "CANCELLED")
    # AWAITING_APPROVAL -> RUNNING (approval_decide approve, audited inside the function)
    t = scn.task(state="AWAITING_APPROVAL")
    assert t.decide("approve") == "approved" and t.status == "RUNNING"
    assert [e["payload"]["to"] for e in _events(x, t) if e["payload"].get("from") == "AWAITING_APPROVAL"] == ["RUNNING"]
    assert len(_events(x, t, "approval.decided")) == 1
    edge("AWAITING_APPROVAL", "RUNNING")
    # AWAITING_APPROVAL -> FAILED (reject and expiry, both inside definer functions)
    t = scn.task(state="AWAITING_APPROVAL")
    assert t.decide("reject") == "rejected" and t.status == "FAILED" and t.row()["finished_at"] is not None
    t = scn.task(state="AWAITING_APPROVAL")
    assert sm.expire_awaiting(x, t) and t.status == "FAILED" and t.row()["failure_reason"] == "APPROVAL_EXPIRED"
    assert len(_events(x, t, "approval.expired")) == 1
    edge("AWAITING_APPROVAL", "FAILED")
    # AWAITING_APPROVAL -> CANCELLED (bp_api, then approval_cancel_pending in the same transaction)
    t = scn.task(state="AWAITING_APPROVAL")
    x.tx_as("bp_api", [("UPDATE tasks SET status = 'CANCELLED' WHERE id = $1", (t.id,)), ("SELECT approval_cancel_pending($1, 'task_cancelled')", (t.id,))])
    assert t.status == "CANCELLED" and x.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "cancelled"
    edge("AWAITING_APPROVAL", "CANCELLED")
    # VERIFYING -> SUCCEEDED / FAILED (verifier_complete, audited inside the function)
    t = scn.task(state="VERIFYING")
    assert t.complete("pass") and t.status == "SUCCEEDED" and t.row()["finished_at"] is not None
    assert len(_events(x, t, "verification.completed")) == 1
    t = scn.task(state="VERIFYING")
    assert t.complete("fail") and t.status == "FAILED" and t.row()["failure_reason"] == "VERIFICATION_FAILED"
    edge("VERIFYING", "SUCCEEDED")
    edge("VERIFYING", "FAILED")
    # VERIFYING -> CANCELLED (bp_api); verifying_started_at stays set
    t = scn.task(state="VERIFYING")
    t.to_cancelled()
    assert t.status == "CANCELLED" and t.row()["verifying_started_at"] is not None
    edge("VERIFYING", "CANCELLED")
    assert sorted(done) == sorted(sm.LEGAL_EDGES) and len(done) == 13
    assert PASS_CHECK  # fixture sanity


@pytest.mark.tc("TC-M.2")
def test_all_29_illegal_pairs_are_rejected_for_every_role(scn, SQLX):
    assert sm.run_m2(scn, SQLX) == []


@pytest.mark.tc("TC-M.3")
def test_terminal_states_are_immutable(scn, SQLX):
    assert sm.run_m3(scn, SQLX) == []


@pytest.mark.tc("TC-M.4")
def test_failure_code_per_edge_matrix_24_legal_52_illegal(scn, SQLX):
    accepted, rejected, problems = sm.run_m4(scn, SQLX)
    assert problems == []
    assert len(accepted) == 24, accepted
    assert len(rejected) == 52 + 4, rejected  # 52 illegal code combos and the 4 NULL-code attempts
    assert len({c for _, c in rejected if c != "<NULL>"}) <= 19


@pytest.mark.tc("TC-M.5")
def test_role_specific_edges(scn, SQLX):
    assert sm.run_m5(scn, SQLX) == []


@pytest.mark.tc("TC-25.16")
def test_per_edge_matrix_including_bp_owner_and_approve_only_in_function(scn, SQLX):
    accepted, rejected, problems = sm.run_m4(scn, SQLX)
    assert problems == [] and len(accepted) == 24
    assert sm.run_m5(scn, SQLX) == []


@pytest.mark.tc("TC-M.6")
def test_transition_table_single_source_equality(SQLX):
    """Python table == task_transition_allowed pairs == the PRD FR-2 table (parsed from the PRD)."""
    from browserpilot.domain.state_machine import LEGAL_EDGES

    py = {(a.value, b.value) for a, b in LEGAL_EDGES}
    assert py == set(sm.LEGAL_EDGES)
    sql = {
        (a, b)
        for a in sm.ALL_STATES
        for b in sm.ALL_STATES
        if SQLX.val("bp_owner", "SELECT task_transition_allowed($1::task_status, $2::task_status)", a, b)
    }
    assert sql == py
    assert _prd_fr2_edges() == py


def _prd_fr2_edges() -> set[tuple[str, str]]:
    text = (ROOT / "docs" / "PRD.md").read_text()
    block = text[text.index("- **FR-2:**") : text.index("- **FR-3:**")]
    edges = set(re.findall(r"^\| `([A-Z_]+)` \| `([A-Z_]+)` \|", block, re.M))
    assert len(edges) == 13, edges
    return edges
