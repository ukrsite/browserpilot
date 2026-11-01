# ruff: noqa: E501
"""Temp-table shadowing of the verifier's own queries (TC-7.14, UC-7-E11 / ST-25 / SI-10).

bp_verifier cannot create anything in ``public`` — and cannot create temp tables either (migration
0003's ``REVOKE TEMPORARY``, QA TC-25.5: "Creation denied"). The deception probe therefore runs on a
role that CAN stage the shadow (the bootstrap superuser, the worst-case compromised session): every
table reference in the verifier's code path must resolve to ``public`` regardless of what the caller's
session search_path sees.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from browserpilot.db.repos import verification as vrepo

from tests.verifier.conftest import customer_params, make_verifying_task, next_rid

pytestmark = pytest.mark.db


@pytest.mark.tc("TC-7.14")
def test_public_schema_write_is_denied_to_bp_verifier(SQLX: Any):  # noqa: N803
    assert SQLX.sqlstate("bp_verifier", "CREATE TABLE public.tasks (id int)") == "42501"
    # temp shadows are denied to app roles too (ST-25: the attack surface is closed at the role level, TC-25.5)
    assert SQLX.sqlstate("bp_verifier", "CREATE TABLE pg_temp.harmless (id int)") == "42501"
    # the legitimate DML surface stays usable — the denials are about creating shadow objects
    assert SQLX.sqlstate("bp_verifier", "SELECT count(*) FROM public.tasks") is None


@pytest.mark.tc("TC-7.14")
def test_temp_shadow_cannot_deceive_claim_or_definer_functions(SQLX: Any, scn):  # noqa: N803
    cust = next_rid()
    t = make_verifying_task(
        SQLX, scn, params=customer_params("Beta Heating"), records=[("customer", cust)]
    )
    fake = str(uuid.uuid5(uuid.NAMESPACE_DNS, "shadow-decoy"))
    chain = str(uuid.uuid4())

    async def probe(conn: Any) -> dict[str, Any]:
        await conn.exec_driver_sql(
            "CREATE TEMP TABLE tasks ON COMMIT DROP AS SELECT * FROM public.tasks WHERE false"
        )
        await conn.exec_driver_sql(
            "CREATE TEMP TABLE audit_events ON COMMIT DROP AS "
            "SELECT * FROM public.audit_events WHERE false"
        )
        await conn.exec_driver_sql(
            "INSERT INTO tasks SELECT * FROM public.tasks WHERE id = $1", (t.id,)
        )
        await conn.exec_driver_sql(
            "UPDATE tasks SET id = $1::uuid, status = 'VERIFYING' WHERE 1 = 1", (fake,)
        )
        # a decoy row that would sort BEFORE the real task if the query saw both
        decoy = await conn.exec_driver_sql(
            "SELECT count(*) FROM tasks WHERE status = 'VERIFYING' "
            "AND (verify_lease_expires_at IS NULL OR verify_lease_expires_at < now())"
        )
        assert decoy.scalar() == 1  # the shadow is visible to this session — the attack is live
        claimed = await vrepo.claim_verifying(conn, "verifier-shadow")
        assert claimed is not None, "claim found nothing under the shadow — it queried the decoy"
        await conn.exec_driver_sql(
            "SELECT public.audit_write($1::uuid, NULL, NULL, 'system'::actor_type, "
            "'task.duplicate_suppressed'::audit_event_type, '{}'::jsonb, NULL)",
            (chain,),
        )
        in_public = await conn.exec_driver_sql(
            "SELECT count(*) FROM public.audit_events WHERE chain_id = $1::uuid", (chain,)
        )
        in_temp = await conn.exec_driver_sql("SELECT count(*) FROM audit_events")
        # leave the pooled connection clean: the temp shadows must not outlive this probe
        await conn.exec_driver_sql("DROP TABLE pg_temp.audit_events")
        await conn.exec_driver_sql("DROP TABLE pg_temp.tasks")
        return {
            "id": claimed["id"],
            "public_rows": in_public.scalar(),
            "temp_rows": in_temp.scalar(),
        }

    # runs as the bootstrap superuser: bp_verifier cannot even stage the shadow (TC-25.5), so the
    # repository's public.-qualified SQL is exercised against a session that genuinely sees a decoy
    out = SQLX.with_conn("postgres", probe, commit=False)  # rollback: the lease never lands
    assert out["id"] == t.id, "claim_verifying resolved a TEMP shadow instead of public.tasks"
    assert out["public_rows"] == 1, (
        "audit_write under a shadowed session skipped public.audit_events"
    )
    assert out["temp_rows"] == 0, "a definer function wrote into the caller's temp table"
    # the real task is untouched by the probe (lease rolled back, still VERIFYING)
    assert t.status == "VERIFYING"
    assert SQLX.val("bp_owner", "SELECT verify_lease_owner FROM tasks WHERE id = $1", t.id) is None
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE chain_id = $1::uuid",
            uuid.UUID(chain),
        )
        == 0
    )  # audit_write rolled back with the probe transaction
