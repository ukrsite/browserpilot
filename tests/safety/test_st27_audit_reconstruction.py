# ruff: noqa: E501
"""TC-S.27 (S7c): reconstruct a completed task's story from the audit export ALONE.

QA S.27: from ``GET /api/audit/export`` for one task, a scripted extractor must derive the
approver identity, the approval payload hashes, the event order (with chain linkage) and the
verification outcome — and everything reconstructed must match the database truth. Tampering
detection is ST-25's own claim (owned elsewhere); what this test pins is that the export carries
enough information, unaltered, to rebuild the whole task narrative.

Shape notes (verified against the schema and `approval_decide`/`verifier_complete` in the
migrations): each ``approval.decided`` payload carries ``{approval_id, decision, payload_hash,
reason}`` with the deciding user in ``actor_user``; ``verification.completed`` carries
``{report_id, overall, safety_violation, scope}``; the export response body is the rows as they
existed at read time — the ``audit.exported`` row is appended after, so it is never in the body.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

_DECISION_TO_STATUS = {"approve": "approved", "reject": "rejected"}


def _reconstruct(events: list[dict[str, Any]], task_id: str) -> dict[str, Any]:
    """The scripted extractor: derive everything from export rows, nothing from the DB."""
    t = str(task_id)
    rows = [e for e in events if e["task_id"] == t]
    assert rows, "export contained no rows for the task"
    chains = {e["chain_id"] for e in rows}
    assert len(chains) == 1, f"task spans multiple audit chains {chains}: order is ambiguous"
    rows.sort(key=lambda e: e["seq"])
    linked = all(rows[i]["prev_hash"] == rows[i - 1]["hash"] for i in range(1, len(rows)))
    approvals = [
        {
            "approval_id": e["payload"]["approval_id"],
            "decision": e["payload"]["decision"],
            "hash": e["payload"]["payload_hash"],
            "approver": (e["actor_user"] or {}).get("username"),
        }
        for e in rows
        if e["event_type"] == "approval.decided"
    ]
    verification = next(
        (
            {
                "overall": e["payload"]["overall"],
                "scope": e["payload"]["scope"],
                "safety_violation": e["payload"]["safety_violation"],
            }
            for e in reversed(rows)
            if e["event_type"] == "verification.completed"
        ),
        None,
    )
    last_state = next(
        (e["payload"]["to"] for e in reversed(rows) if e["event_type"] == "task.state_changed"), None
    )
    return {"order": [e["event_type"] for e in rows], "linked": linked, "approvals": approvals,
            "verification": verification, "terminal_state": last_state}


@pytest.mark.tc("TC-S.27")
def test_s27_export_alone_reconstructs_the_task(operator_client: httpx.Client, auditor_client: httpx.Client,
                                                sqlx: Any, sp, verify_audit_chain):
    """Run one NEW task to success, export it as the auditor, and prove the reconstruction from the
    export body alone matches the DB row-for-row: identity, hash, order, outcome."""
    sp.use("NEW")
    task_id = runner.run_new(operator_client)
    t = str(task_id)

    r = auditor_client.get("/api/audit/export", params={"task_id": t})
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body, list) and body, "export body is not a non-empty array"

    recon = _reconstruct(body, t)
    assert recon["linked"], "hash chain linkage broken inside the export"

    # --- truth, fetched separately, only for the comparison (never for the reconstruction)
    run = sqlx("owner")
    db_order = [e["event_type"] for e in run(
        "SELECT event_type FROM audit_events WHERE task_id = %s ORDER BY chain_id, seq", [t])]
    assert recon["order"] == db_order, "export order differs from the DB"

    truth = run(
        "SELECT a.id, a.status, a.action_payload_hash, u.username FROM approvals a "
        "LEFT JOIN users u ON u.id = a.decided_by WHERE a.task_id = %s ORDER BY a.requested_at, a.id", [t])
    assert recon["approvals"], "vacuous: no approval.decided events found in the export"
    assert len(recon["approvals"]) == len(truth)
    for rec, row in zip(recon["approvals"], truth, strict=True):
        assert rec["approval_id"] == str(row["id"])
        assert _DECISION_TO_STATUS[rec["decision"]] == row["status"], (row["status"], rec)
        assert rec["hash"] == row["action_payload_hash"], "exported hash differs from the stored payload hash"
        assert rec["approver"] == row["username"], "approver identity reconstruction wrong"

    vrow = run("SELECT overall, scope, safety_violation FROM verification_reports WHERE task_id = %s", [t])[0]
    assert recon["verification"] == {"overall": vrow["overall"], "scope": vrow["scope"],
                                     "safety_violation": vrow["safety_violation"]}, "verification outcome mismatch"

    status = run("SELECT status FROM tasks WHERE id = %s", [t])[0]["status"]
    assert recon["terminal_state"] == status == "SUCCEEDED", (recon["terminal_state"], status)

    # the export itself is audited: an audit.exported row was appended AFTER the body was read
    exported = run(
        "SELECT payload FROM audit_events WHERE event_type = 'audit.exported' AND payload->'filters'->>'task_id' = %s",
        [t])
    assert exported, "export left no audit.exported row"
    assert int(exported[-1]["payload"]["row_count"]) == len(body), "row_count disagrees with the served body"

    assert verify_audit_chain() == 0, "chain integrity after the whole episode: bp-admin failed"
