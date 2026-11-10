# ruff: noqa: E501
"""TC-N.2 (plan S9, T3): approval decision → first dispatched step lands sub-second with LISTEN, correct
without it — the polling fallback (≤ 1 s) must carry the queue on its own.

Both legs run the decision inside ONE in-container probe so the measurement never includes docker-exec
spin-up: the script logs in against ``127.0.0.1:8000``, waits for the pending approval, POSTs the decision
(asserting the task is already ``RUNNING`` when the response returns — ``approval_decide`` flips the edge
synchronously), then polls ``task_steps`` for a ``dispatched`` row on the DB clock every 20 ms and prints
the elapsed seconds. Host-side `sqlx` sampling is far too slow for a 2 s budget, and a wall-clock sleep is
forbidden for correctness by the testing rules — this is a latency measurement with a bounded deadline, the
pattern ``test_ready_latency`` already uses.

Leg 2 disables the ``approvals_notify_trg`` as owner so no ``approval_decided`` wake can fire: correctness
must come from the 1 s orchestrator poll alone. The trigger is re-armed in ``finally``; armed is asserted
before (``'O'`` or ``'A'`` — owner fixtures legitimately leave ENABLE ALWAYS on guarded tables, this one
starts from the 0003 baseline), ``'D'`` during the leg and ``'O'`` again after the re-arm.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.integration.core.test_provider_wire_runs import NEW_INVOICE, _wait
from tests.integration.scan import runner

pytestmark = [pytest.mark.e2e, pytest.mark.tc("TC-N.2")]

def _probe_source() -> str:
    return (
        "import asyncio, json, os, sys, time\n"
        "import asyncpg, httpx\n"
        "origin, task_id, decision = sys.argv[1:4]\n"
        "pw = sys.stdin.readline().strip()\n"
        "c = httpx.Client(base_url='http://127.0.0.1:8000', headers={'Origin': origin}, timeout=30)\n"
        "r = c.post('/api/auth/login', json={'username': 'olivia', 'password': pw})\n"
        "assert r.status_code == 200, r.text\n"
        "csrf = r.json()['csrf_token']\n"
        "appr = None\n"
        "for _ in range(300):\n"
        "    items = c.get('/api/approvals', params={'task_id': task_id}).json()['items']\n"
        "    pend = [a for a in items if a['status'] == 'pending']\n"
        "    if pend:\n"
        "        appr = pend[0]\n"
        "        break\n"
        "    time.sleep(0.1)\n"
        "assert appr, 'no pending approval appeared'\n"
        "r = c.post('/api/approvals/' + appr['id'] + '/decision',\n"
        "           json={'decision': decision, 'payload_hash': appr['payload_hash']},\n"
        "           headers={'X-CSRF-Token': csrf})\n"
        "assert r.status_code == 200, r.text\n"
        "status_after = c.get('/api/tasks/' + task_id).json()['status']\n"
        "async def measure():\n"
        "    dsn = os.environ['BP_API_DATABASE_URL'].replace('+asyncpg', '')\n"
        "    import uuid\n"
        "    conn = await asyncpg.connect(dsn)\n"
        "    t0 = await conn.fetchval('SELECT now()')\n"
        "    while True:\n"
        "        hit = await conn.fetchval(\n"
        "            'SELECT 1 FROM task_steps WHERE task_id = $1 AND state = $2 LIMIT 1',\n"
        "            uuid.UUID(task_id), 'dispatched')\n"
        "        now = await conn.fetchval('SELECT now()')\n"
        "        el = (now - t0).total_seconds()\n"
        "        if hit is not None or el > 15.0:\n"
        "            return el if hit is not None else None\n"
        "        await asyncio.sleep(0.02)\n"
        "elapsed = asyncio.new_event_loop().run_until_complete(measure())\n"
        "print(json.dumps({'elapsed': elapsed, 'status_after': status_after}))\n"
    )


def _trigger_state(sqlx: Any) -> str:
    rows = sqlx("owner")(
        "SELECT t.tgenabled::text AS e FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
        " WHERE c.relname = 'approvals' AND t.tgname = 'approvals_notify_trg'"
        " AND NOT t.tgisinternal"
    )
    assert rows, "approvals_notify_trg is missing"
    return str(rows[0]["e"])


def _trigger_armed(sqlx: Any) -> bool:
    # 'O' is the migration-0003 baseline; 'A' (ENABLE ALWAYS) is what the owner-side test
    # fixtures legitimately leave behind; only 'D' (or 'R' replica-disabling) means "no wakes".
    return _trigger_state(sqlx) in ("O", "A")


def _run_leg(operator_client: httpx.Client, sp: Any, sqlx: Any, stack: Any, budget_s: float) -> None:
    sp.use("NEW")
    tid = runner.submit(operator_client, NEW_INVOICE)
    try:
        assert _wait(operator_client, tid, {"AWAITING_APPROVAL"})["status"] == "AWAITING_APPROVAL"
        out = stack.run(
            "exec", "-T", "api", "python", "-c", _probe_source(), stack.env["BP_API_PUBLIC_ORIGIN"], tid, "approve",
            input=stack.env["BP_TEST_OPERATOR_PASSWORD"], timeout=120,
        ).stdout.strip()
        data = json.loads(out.splitlines()[-1])
        assert data["status_after"] == "RUNNING", data  # the decision edge is synchronous in the response
        assert data["elapsed"] is not None, f"no dispatched step within the probe deadline: {data}"
        assert data["elapsed"] < budget_s, f"decision->dispatch {data['elapsed']:.2f}s > {budget_s}s"
    finally:
        runner.cancel_live(operator_client, sqlx)


def test_decision_to_dispatch_with_listen(operator_client: httpx.Client, sp: Any, sqlx: Any, stack: Any) -> None:
    """LISTEN/NOTIFY path: the wake is a latency optimization — with the trigger live, dispatch is sub-2 s."""
    _run_leg(operator_client, sp, sqlx, stack, budget_s=2.0)


def test_decision_to_dispatch_poll_only(operator_client: httpx.Client, sp: Any, sqlx: Any, stack: Any) -> None:
    """With ``approvals_notify_trg`` disabled no wake can fire: the 1 s orchestrator poll alone must carry
    the queue — bounded at 3 s, and the trigger is re-armed exactly as migration 0003 created it."""
    assert _trigger_armed(sqlx), f"trigger not armed at leg start (tgenabled={_trigger_state(sqlx)!r})"
    sqlx("owner")("ALTER TABLE approvals DISABLE TRIGGER approvals_notify_trg")
    try:
        assert _trigger_state(sqlx) == "D", _trigger_state(sqlx)
        _run_leg(operator_client, sp, sqlx, stack, budget_s=3.0)
    finally:
        sqlx("owner")("ALTER TABLE approvals ENABLE TRIGGER approvals_notify_trg")
        assert _trigger_state(sqlx) == "O", _trigger_state(sqlx)
