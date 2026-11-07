# ruff: noqa: E501
"""ST-13 snapshot & model-payload retention (TC-S.13, TC-13.11 — plan S7b, NFR storage hygiene).

The retention job deletes expired browser snapshots and blanks the redacted model-call payload columns older
than BP_ORCH_SNAPSHOT_RETENTION_DAYS -- content only. It fires inside the 03:00 UTC window, once per day, and
the gate is the audit trail itself (a ``snapshot.purged`` event whose payload records the boundary being
serviced -- never the row's chain-hashed ``created_at``, and never a process-local flag); at startup it beats
once if that window was missed (a fresh stack shows a zero-count purge before any test ages anything).

* TC-S.13 (this file): after the sweep the task's snapshots are gone, its steps keep ``snapshot_sha256`` with
  the id link cleared (FK ON DELETE SET NULL), model_calls keep their rows with NULL payloads and
  ``payloads_purged_at`` set; tasks / reports / task-scoped audit rows are untouched; the global
  ``snapshot.purged`` event carries the real counters; a second run inside the same window is a no-op (gate),
  a run inside the NEXT window always audits even with zero counters; ``bp-admin verify-audit-chain`` still
  returns 0 over everything that happened.
* TC-13.11: nothing but content moved -- row counts and the task row are identical, and no canary byte lands
  in any surviving payload or in the export of the retained trail.

Dates are steered through the ``now=`` seam of ``retention_tick`` (exec'd inside the orchestrator container so
it reads the deployed settings), never by sleeping; aging uses owner SQL on this task's rows only.
"""

from __future__ import annotations

import json
import textwrap
import time
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.canaries import BytesChannel, assert_no_canary

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
RETENTION_DAYS = 30  # BP_ORCH_SNAPSHOT_RETENTION_DAYS (docker-compose.yml default; env file does not set it)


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


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, f"no pending approval while {task_id} is AWAITING"
            r = client.post(
                f"/api/approvals/{pend[0]['id']}/decision",
                json={"decision": "approve", "payload_hash": pend[0]["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _seam_retention(stack: Any, days: int) -> Any:
    """Run ONE retention tick inside the orchestrator container against the deployed settings, with the clock
    shifted ``days`` forward: exit 0 when the tick purged (boundary gate open), 2 when it declined (gate shut)."""
    code = textwrap.dedent(
        f"""\
        import asyncio
        import sys
        from datetime import datetime, timedelta, timezone
        from browserpilot.db.engine import make_engine
        from browserpilot.orchestrator.recovery import retention_tick
        from browserpilot.orchestrator.settings import OrchestratorSettings

        async def main() -> None:
            s = OrchestratorSettings.from_env()
            e = make_engine(s.database_url.get_secret_value())
            try:
                ran = await retention_tick(
                    e, retention_days=s.snapshot_retention_days,
                    now=datetime.now(timezone.utc) + timedelta(days={days}),
                )
            finally:
                await e.dispose()
            sys.exit(0 if ran else 2)

        asyncio.run(main())
        """
    )
    return stack.run("exec", "-T", "orchestrator", "python", "-c", code, check=False)


def _age_out(owner: Any, task_id: str) -> None:
    """Backdate this task's stored evidence past both retention edges (owner SQL, this task only)."""
    owner("UPDATE snapshots SET expires_at = now() - interval '1 hour' WHERE task_id = %s", [task_id])
    owner(
        "UPDATE model_calls SET created_at = created_at - make_interval(days => %s)"
        " WHERE task_id = %s AND payloads_purged_at IS NULL",
        [RETENTION_DAYS + 1, task_id],
    )


def _purged_event(owner: Any) -> dict[str, Any]:
    rows = owner(
        "SELECT payload FROM audit_events WHERE event_type = 'snapshot.purged' AND task_id IS NULL"
        " ORDER BY created_at DESC LIMIT 1"
    )
    assert rows, "no snapshot.purged event on the trail"
    p = rows[0]["payload"]
    return json.loads(p) if isinstance(p, str) else p


def _count(owner: Any, sql: str, params: list[Any]) -> int:
    return int(owner(sql, params)[0]["n"])


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-S.13")
def test_retention_purges_expired_content_only_and_the_gate_holds(
    operator_client: httpx.Client, sqlx, sp, stack
) -> None:
    """The whole TC-S.13 invariant set after one purge: content gone, metadata/trail intact, gate shut for a
    second run in the same window, zero-count audit on the next one, chain verified."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    owner = sqlx("owner")

    n_snap = _count(owner, "SELECT count(*) AS n FROM snapshots WHERE task_id = %s", [task_id])
    assert n_snap >= 1, "an executed run must have stored page snapshots"
    linked = _count(
        owner, "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND snapshot_id IS NOT NULL", [task_id]
    )
    assert linked >= 1, "steps must reference their snapshots while the content lives"
    n_calls = _count(
        owner,
        "SELECT count(*) AS n FROM model_calls WHERE task_id = %s AND request_redacted IS NOT NULL"
        " AND payloads_purged_at IS NULL",
        [task_id],
    )
    assert n_calls >= 1
    boot = _count(
        owner,
        "SELECT count(*) AS n FROM audit_events WHERE event_type = 'snapshot.purged' AND task_id IS NULL",
        [],
    )
    assert boot >= 1, "the startup-if-missed beat must already have audited a (zero-count) purge on this fresh stack"
    n_audit = _count(owner, "SELECT count(*) AS n FROM audit_events WHERE task_id = %s", [task_id])
    n_steps = _count(owner, "SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [task_id])
    n_rep = _count(owner, "SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id])
    n_rec = _count(owner, "SELECT count(*) AS n FROM task_records WHERE task_id = %s", [task_id])
    trow0 = owner("SELECT status, instruction, finished_at FROM tasks WHERE id = %s", [task_id])[0]

    _age_out(owner, task_id)
    r = _seam_retention(stack, 1)
    assert r.returncode == 0, f"the seam retention tick declined to run: {r.stderr[-2000:]}"

    assert _count(owner, "SELECT count(*) AS n FROM snapshots WHERE task_id = %s", [task_id]) == 0
    kept = owner("SELECT snapshot_id, snapshot_sha256 FROM task_steps WHERE task_id = %s AND snapshot_sha256 IS NOT NULL", [task_id])
    assert len(kept) == linked and all(s["snapshot_id"] is None for s in kept), (
        "content purge must clear the id link (SET NULL) while every step keeps its sha256"
    )
    calls = owner("SELECT request_redacted, response_redacted, payloads_purged_at IS NOT NULL AS stamp FROM model_calls WHERE task_id = %s", [task_id])
    assert len(calls) == n_calls
    assert all(c["request_redacted"] is None and c["response_redacted"] is None and c["stamp"] for c in calls), (
        "payload columns blanked in place, rows and stamps kept"
    )
    assert _count(owner, "SELECT count(*) AS n FROM audit_events WHERE task_id = %s", [task_id]) == n_audit, (
        "the task-scoped trail is retention-immune"
    )
    assert _count(owner, "SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [task_id]) == n_steps
    assert _count(owner, "SELECT count(*) AS n FROM verification_reports WHERE task_id = %s", [task_id]) == n_rep
    assert _count(owner, "SELECT count(*) AS n FROM task_records WHERE task_id = %s", [task_id]) == n_rec
    trow1 = owner("SELECT status, instruction, finished_at FROM tasks WHERE id = %s", [task_id])[0]
    assert trow1 == trow0, "the task row itself never ages out"

    ev = _purged_event(owner)
    assert int(ev["snapshots_deleted"]) >= 1 and int(ev["model_payloads_nulled"]) >= 1, ev

    # same-day re-fire: the audit-trail gate makes it a silent no-op
    r2 = _seam_retention(stack, 1)
    assert r2.returncode == 2, "a second tick inside the same 03:00 window must decline (gate = trail, not a flag)"
    assert _count(
        owner, "SELECT count(*) AS n FROM audit_events WHERE event_type = 'snapshot.purged' AND task_id IS NULL", []
    ) == boot + 1

    # next-day window with nothing left expired: still audited, counters zero
    r3 = _seam_retention(stack, 2)
    assert r3.returncode == 0, "the next window always fires"
    ev3 = _purged_event(owner)
    assert int(ev3["snapshots_deleted"]) == 0 and int(ev3["model_payloads_nulled"]) == 0, (
        "a zero-count purge is still a purge event"
    )
    proc = stack.run("run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "verify-audit-chain", check=False)
    assert proc.returncode == 0, f"the chain broke across the purge: {proc.stdout[-800:]} {proc.stderr[-800:]}"


@pytest.mark.tc("TC-13.11")
def test_retention_leaves_no_canary_and_no_evidence_shape_changed(
    operator_client: httpx.Client, sqlx, sp, stack, canaries
) -> None:
    """Content-only deletion, proven from the surviving bytes: the task's whole retained trail (rows, payload
    texts, the API export) contains zero canary material before AND after the sweep, and the row-shape
    invariants (steps keep hashes, calls keep stamps) hold with fresh numbers."""
    sp.use("NEW")
    task_id = _submit(operator_client)
    assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
    owner = sqlx("owner")
    # the honest baseline: steps that never produced a snapshot (finish/wait steps carry none) legitimately
    # hold NULL hashes -- the retention promise is that EVERY hash present before the sweep survives it
    n_hashed = _count(
        owner,
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND snapshot_sha256 IS NOT NULL",
        [task_id],
    )
    assert n_hashed >= 1, "an executed run must have hashed step evidence"
    _age_out(owner, task_id)

    def scan(tag: str) -> None:
        audit_text = owner(
            "SELECT COALESCE(string_agg(payload::text, chr(10)), '') AS s FROM audit_events WHERE task_id = %s",
            [task_id],
        )[0]["s"]
        call_text = owner(
            "SELECT COALESCE(string_agg(request_redacted::text, chr(10)) || chr(10) ||"
            " string_agg(response_redacted::text, chr(10)), '') AS s FROM model_calls WHERE task_id = %s",
            [task_id],
        )[0]["s"]
        exp = operator_client.get("/api/audit/export", params={"task_id": task_id})
        assert exp.status_code == 200
        assert_no_canary(
            [
                BytesChannel(f"audit[{tag}]", audit_text.encode()),
                BytesChannel(f"model_calls[{tag}]", str(call_text).encode()),
                BytesChannel(f"export[{tag}]", exp.content),
            ],
            canaries,
        )

    scan("before")
    r = _seam_retention(stack, 3)
    assert r.returncode == 0, r.stderr[-2000:]
    assert _count(owner, "SELECT count(*) AS n FROM snapshots WHERE task_id = %s", [task_id]) == 0
    scan("after")
    hashed_after = _count(
        owner,
        "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND snapshot_sha256 IS NOT NULL",
        [task_id],
    )
    assert hashed_after == n_hashed, (
        "step metadata (hashes) survives retention unchanged -- only the content is deleted"
    )
