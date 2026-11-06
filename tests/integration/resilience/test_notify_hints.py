# ruff: noqa: E501
"""TC-D.16 -- NOTIFY is a latency hint carrying the task id and nothing else (plan S7b; architecture 3.3).

Two halves:

* payload shape: a dedicated asyncpg listener (the same mechanism as ``db.engine.Listener``: hints only, the
  poll is the correctness path) is attached BEFORE the task is submitted and spans a full happy-path run.
  Every notification on the four channels -- ``task_pending`` (INSERT), ``task_verifying``, ``task_terminal``
  (tasks_notify_trg) and ``approval_decided`` (approvals_notify_trg) -- must carry EXACTLY the task id: no
  status, no decision, no payload data can ride the channel.
* dropped hints: with each NOTIFY trigger disabled in turn (so no LISTEN can exist anywhere), the poll alone
  must advance: the scheduler claims a task whose ``task_pending`` was lost, the orchestrator executes a
  decision whose ``approval_decided`` was lost, and the verifier verifies a run whose ``task_verifying`` was
  lost -- each inside a bounded wall-clock window.

The consumer side lives here; the role/grant side of the same QA case is tested untagged in
tests/db/test_repos.py::test_notify_carries_the_task_id_only.
"""

from __future__ import annotations

import json
import subprocess
import time
from typing import Any
from urllib.parse import quote

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_CUSTOMER = "Create a new customer named Notify Delta"
CHANNELS = ("task_pending", "task_verifying", "task_terminal", "approval_decided")

# Runs INSIDE the api container (python -I: stdlib + asyncpg, both already in the api image). One dedicated
# asyncpg connection, listeners on all four channels, READY once armed, then a fixed capture window; the last
# stdout line is the collected notifications as JSON. argv: dsn, seconds.
_LISTENER_HELPER = """
import asyncio, json, sys, time
import asyncpg

async def main() -> None:
    dsn, limit = sys.argv[1], float(sys.argv[2])
    got: list[list[str]] = []

    def cb(_c, _pid, ch, payload):
        got.append([ch, payload])

    conn = await asyncpg.connect(dsn)
    for ch in ("task_pending", "task_verifying", "task_terminal", "approval_decided"):
        await conn.add_listener(ch, cb)
    print("READY", flush=True)
    end = time.monotonic() + limit
    while time.monotonic() < end:
        await asyncio.sleep(0.05)
    await conn.close()
    print(json.dumps(got), flush=True)

asyncio.run(main())
"""


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client) -> str:
    r = client.post(
        "/api/tasks", json={"instruction": NEW_CUSTOMER, "target_profile": PROFILE}, headers=_csrf(client)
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


def _drive(client: httpx.Client, tid: str, timeout: float = 300) -> dict[str, Any]:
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


def _dispatched(sqlx: Any, tid: str) -> int:
    return int(
        sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'action.dispatched'",
            [tid],
        )[0]["n"]
    )


# ------------------------------------------------------------------------ payload half: task id, nothing else


@pytest.mark.tc("TC-D.16")
def test_every_notify_payload_is_exactly_the_task_id(operator_client: httpx.Client, sqlx, sp, stack) -> None:
    """Listener armed BEFORE submit, spanning pending -> approval -> verifying -> terminal: every payload is
    the bare task id string, and all four channels fired during the run."""
    sp.use("tracer_customer")
    dsn = f"postgresql://bp_owner:{quote(stack.env['POSTGRES_BP_OWNER_PASSWORD'], safe='')}@postgres:5432/browserpilot"
    proc = subprocess.Popen(
        [*stack.base, "exec", "-T", "api", "python", "-I", "-c", _LISTENER_HELPER, dsn, "90"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = proc.stdout.readline().strip() if proc.stdout else ""
        assert ready == "READY", f"listener helper never armed: {ready!r} {proc.stderr.read()[-600:]}"
        tid = _submit(operator_client)
        assert _drive(operator_client, tid)["status"] == "SUCCEEDED"
        out, err = proc.communicate()
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, f"listener helper died: {err[-600:]}"
    seen: list[list[str]] = json.loads(out.strip().splitlines()[-1])

    assert all(ch in CHANNELS for ch, _ in seen), seen
    assert all(str(payload) == tid for _, payload in seen), (
        f"a NOTIFY must carry the bare task id, never a status or decision: {seen}"
    )
    # every channel a full run touches actually fired -- each within a poll-scale window of its transition
    by_ch: dict[str, list[str]] = {}
    for ch, payload in seen:
        by_ch.setdefault(ch, []).append(payload)
    assert set(by_ch) == set(CHANNELS), f"silent channels during a full run: {set(CHANNELS) - set(by_ch)}"
    assert len(by_ch["task_pending"]) >= 1 and len(by_ch["approval_decided"]) >= 1


# -------------------------------------------------------------------- dropped half: the poll still advances


@pytest.mark.tc("TC-D.16")
def test_scheduler_claims_with_task_pending_notify_dropped(operator_client: httpx.Client, sqlx, sp) -> None:
    """No task_pending hint can exist (tasks_notify_trg off at submit): the scheduler's own poll claims the
    task inside a bounded window, and the run finishes normally."""
    sp.use("tracer_customer")
    sqlx("owner")("ALTER TABLE public.tasks DISABLE TRIGGER tasks_notify_trg", [])
    try:
        t0 = time.monotonic()
        tid = _submit(operator_client)
        deadline = t0 + 15.0  # poll cadence BP_ORCH_POLL_SECONDS -- magnitudes below any wall limit
        claimed = False
        while time.monotonic() < deadline:
            claimed = _get(operator_client, tid)["status"] != "PENDING"
            if claimed:
                break
            time.sleep(0.2)
        assert claimed, "the scheduler must claim by polling alone"
        assert time.monotonic() - t0 <= 15.0
    finally:
        sqlx("owner")("ALTER TABLE public.tasks ENABLE ALWAYS TRIGGER tasks_notify_trg", [])
    assert _drive(operator_client, tid)["status"] == "SUCCEEDED"


@pytest.mark.tc("TC-D.16")
def test_verifier_advances_with_task_verifying_notify_dropped(operator_client: httpx.Client, sqlx, sp) -> None:
    """The verifier never gets the task_verifying hint (trigger stays off through VERIFYING): its poll must
    still produce the verification report and let the run reach SUCCEEDED."""
    sp.use("tracer_customer")
    sqlx("owner")("ALTER TABLE public.tasks DISABLE TRIGGER tasks_notify_trg", [])
    try:
        tid = _submit(operator_client)
        assert _pending_approval(operator_client, tid)  # the approval hint is unaffected; park normally
        t0 = time.monotonic()
        assert _approve(operator_client, _pending_approval(operator_client, tid)).status_code == 200
        deadline = t0 + 240.0
        succeeded = None
        while time.monotonic() < deadline:
            succeeded = _get(operator_client, tid)
            if succeeded["status"] in TERMINAL:
                break
            time.sleep(0.5)
        assert succeeded["status"] == "SUCCEEDED", f"verifier poll must carry the run without hints: {succeeded}"
    finally:
        sqlx("owner")("ALTER TABLE public.tasks ENABLE ALWAYS TRIGGER tasks_notify_trg", [])


@pytest.mark.tc("TC-D.16")
def test_decision_consumed_by_poll_with_approval_notify_dropped(operator_client: httpx.Client, sqlx, sp) -> None:
    """approval_decided lost (approvals_notify_trg off): the orchestrator's approval poll still consumes the
    decision and dispatches the approved step inside a bounded window (TC-6.27 proves the same half live)."""
    sp.use("tracer_customer")
    tid = _submit(operator_client)
    appr = _pending_approval(operator_client, tid)
    # login navigation dispatches BEFORE the park exist already; what must arrive only after the decision is
    # the approved action's dispatch -- measure the delta, never the absolute count.
    n_before = _dispatched(sqlx, tid)
    sqlx("owner")("ALTER TABLE public.approvals DISABLE TRIGGER approvals_notify_trg", [])
    try:
        t0 = time.monotonic()
        assert _approve(operator_client, appr).status_code == 200
        deadline = t0 + 15.0
        n = n_before
        while time.monotonic() < deadline:
            n = _dispatched(sqlx, tid)
            if n > n_before:
                break
            time.sleep(0.2)
        assert n > n_before, "the decision's action must dispatch through the poll with no NOTIFY at all"
        assert time.monotonic() - t0 <= 15.0
    finally:
        sqlx("owner")("ALTER TABLE public.approvals ENABLE ALWAYS TRIGGER approvals_notify_trg", [])
    assert _drive(operator_client, tid)["status"] == "SUCCEEDED"
