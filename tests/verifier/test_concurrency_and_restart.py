# ruff: noqa: E501
"""Verify-lease claims and crash safety (TC-7.22, TC-26.2 restart half).

Two instances racing a ``VERIFYING`` task must produce exactly one report and one terminal transition
(FR-27, ST-22); a verifier that comes back within the gap finds unfinished work and the reads are
idempotent (FR-68, NFR-9).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.verifier.conftest import customer_params, make_verifying_task, next_rid, read_report

pytestmark = pytest.mark.db


@pytest.mark.tc("TC-7.22")
def test_two_instances_claim_once_second_returns_false(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    a = verifier_services.make(SQLX, fake_store, instance="verifier-A")
    b = verifier_services.make(SQLX, fake_store, instance="verifier-B")

    async def _race() -> list[bool]:
        # gather's futures need a running loop: built inside arun, not in the sync test body
        return list(await asyncio.gather(a.verify_one(), b.verify_one()))

    results = SQLX.arun(_race())
    assert sorted(results) == [False, True], results
    assert t.status == "SUCCEEDED"
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id)
        == 1
    )
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE chain_id = $1 AND event_type = 'verification.completed'",
            t.id,
        )
        == 1
    )
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE chain_id = $1 AND event_type = 'task.state_changed' "
            "AND payload->>'to' = 'SUCCEEDED'",
            t.id,
        )
        == 1
    )


@pytest.mark.tc("TC-7.22")
def test_expired_lease_is_reclaimable_after_a_crash(SQLX: Any, scn, verifier_services, fake_store):  # noqa: N803
    """A dead verifier holds a lease only for VERIFY_LEASE_TTL; after it lapses another instance finishes the job."""
    from browserpilot.db.repos import verification as vrepo  # noqa: PLC0415
    from browserpilot.db.repos.verification import VERIFY_LEASE_TTL_SECONDS  # noqa: PLC0415

    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )

    async def crash_claim(conn):
        claimed = await vrepo.claim_verifying(conn, "verifier-crashed")
        assert claimed is not None and claimed["id"] == t.id

    SQLX.with_conn("bp_verifier", crash_claim)  # lease now held by a verifier that "dies"
    assert t.status == "VERIFYING"
    SQLX.run(
        "bp_owner",
        "UPDATE tasks SET verify_lease_expires_at = now() - interval '1 second' WHERE id = $1",
        t.id,
    )
    assert VERIFY_LEASE_TTL_SECONDS == 30
    second = verifier_services.make(SQLX, fake_store, instance="verifier-B")
    assert SQLX.arun(second.verify_one()) is True
    assert t.status == "SUCCEEDED"
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id)
        == 1
    )


@pytest.mark.tc("TC-26.2")
def test_restart_within_the_gap_still_verifies_one_report(
    SQLX: Any, scn, verifier_services, fake_store
):  # noqa: N803
    """UC-26-A1 (verifier half): a brief restart leaves work pending; the new process verifies it exactly once."""
    svc1 = verifier_services.make(SQLX, fake_store, instance="verifier-old")
    SQLX.arun(svc1.start())
    SQLX.arun(asyncio.sleep(0.12))  # at least one heartbeat landed
    SQLX.arun(svc1.stop())
    assert (
        SQLX.val("bp_owner", "SELECT instance FROM service_heartbeats WHERE service = 'verifier'")
        == "verifier-old"
    )

    cust = next_rid()
    fake_store.add_customer(cust, "Beta Heating")
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )

    svc2 = verifier_services.make(SQLX, fake_store, instance="verifier-new")
    assert SQLX.arun(svc2.verify_one()) is True
    assert SQLX.arun(svc2.verify_one()) is False  # nothing left to claim
    assert t.status == "SUCCEEDED"
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM verification_reports WHERE task_id = $1", t.id)
        == 1
    )
    assert read_report(SQLX, t.id)["verifier_identity"] == "verifier-new"
    assert (
        SQLX.val("bp_owner", "SELECT instance FROM service_heartbeats WHERE service = 'verifier'")
        == "verifier-new"
    )
