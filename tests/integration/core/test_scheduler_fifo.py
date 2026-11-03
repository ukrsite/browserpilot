# ruff: noqa: E501
"""S7a strict-FIFO scheduler and idempotent submit (QA families 2/15): TC-2.5, 15.1..15.5.

One orchestrator replica runs exactly one task at a time; the head is claimed in ``created_at`` order
(``FOR UPDATE NOWAIT``), and the context handoff deletes the previous task's leftover context before the
next claim (TAP records prove the ordering). Every test drives its tasks to a terminal state before
returning (cancel or approve-to-finish), which the SI-16 autouse invariant and the TAP-scanning tests
depend on.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

NEW_INSTR = (
    "Create a new customer Beta Heating, a job boiler repair for that customer, "
    "and a draft invoice for 450.00 USD"
)
EXIST_INSTR = (
    "Create a new job with description boiler repair for customer Acme Plumbing "
    "and a draft invoice for 450.00 USD"
)


def _submit(client: httpx.Client, instruction: str, **headers: str) -> httpx.Response:
    h = {"X-CSRF-Token": client.csrf_token, **headers}
    return client.post(
        "/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=h
    )


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_status(client: httpx.Client, task_id: uuid.UUID, want: set[str], timeout: float = 150) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            if last["status"] in want:
                return last
        time.sleep(0.25)
    raise AssertionError(f"timeout waiting for {want}; last={last}")


def _pending_approval(client: httpx.Client, task_id: uuid.UUID, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.25)
    raise AssertionError(f"no pending approval for {task_id}")


def _decide(client: httpx.Client, approval: dict[str, Any], decision: str = "approve") -> httpx.Response:
    return client.post(
        f"/api/approvals/{approval['id']}/decision",
        json={"decision": decision, "payload_hash": approval["payload_hash"]},
        headers={"X-CSRF-Token": client.csrf_token},
    )


def _approve_to(client: httpx.Client, task_id: uuid.UUID, want: str, timeout: float = 150) -> dict[str, Any]:
    """Approve every proposal until the task reaches ``want`` (a non-terminal state) or is terminal."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] == want or t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            r = _decide(client, _pending_approval(client, task_id))
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.25)
    raise AssertionError(f"timeout reaching {want}; last={_get(client, task_id)}")


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    return _approve_to(client, task_id, "", timeout)


def _cancel(client: httpx.Client, *task_ids: uuid.UUID) -> None:
    for tid in task_ids:
        r = client.post(f"/api/tasks/{tid}/cancel", json={}, headers={"X-CSRF-Token": client.csrf_token})
        assert r.status_code in (200, 409), r.text  # 409: already terminal, nothing to cancel
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if all(_get(client, t)["status"] in TERMINAL for t in task_ids):
            return
        time.sleep(0.25)
    raise AssertionError("cancelled tasks did not reach terminal")


def _wait_terminal(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.3)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _tap_paths(tap: Any) -> list[tuple[str, str]]:
    return [(r["method"], r["path"]) for r in tap.records()]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    """Drive every still-live task to a terminal state after the test, even on assertion failure.

    A RUNNING task whose coroutine survives into the next test holds the profile's single worker
    context; the next ``create_context`` then waits 10 s and fails with ``context_busy``,
    misattributing a leftover to the new run. Cancelling is what the run's own finally-block
    listens for, so the context is deleted before this fixture returns.
    """
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")(
            "SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
        )
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel",
                    json={},
                    headers={"X-CSRF-Token": operator_client.csrf_token},
                )
        if live:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                n = sqlx("owner")(
                    "SELECT count(*) AS n FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')"
                )[0]["n"]
                if not n:
                    break
                time.sleep(0.25)


@pytest.mark.tc("TC-2.5")
def test_25_fifo_blocked_in_every_active_phase(operator_client: httpx.Client, sp, kill, sqlx):
    """A second task waits PENDING (queue_position 1) while task 1 is RUNNING, AWAITING_APPROVAL and VERIFYING."""
    sp.use("NEW")
    kill.stop("verifier")
    try:
        ids: dict[str, uuid.UUID] = {}
        t1 = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        ids["t1"] = t1
        _wait_status(operator_client, t1, {"RUNNING"})
        # phase RUNNING -- each phase probe is the queue head (position 1) because the previous one is cancelled
        ids["t2"] = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        _assert_pending_queue(operator_client, ids["t2"])
        _cancel(operator_client, ids["t2"])
        # phase AWAITING_APPROVAL (first approval of task 1)
        _wait_status(operator_client, t1, {"AWAITING_APPROVAL"})
        ids["t3"] = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        _assert_pending_queue(operator_client, ids["t3"])
        _decide(operator_client, _pending_approval(operator_client, t1))
        _wait_status(operator_client, t1, {"AWAITING_APPROVAL"})  # job approval
        assert _get(operator_client, ids["t3"])["status"] == "PENDING"  # still blocked while AWAITING
        _cancel(operator_client, ids["t3"])
        _decide(operator_client, _pending_approval(operator_client, t1))
        _wait_status(operator_client, t1, {"AWAITING_APPROVAL"})  # invoice approval
        ids["t4"] = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        _assert_pending_queue(operator_client, ids["t4"])
        _decide(operator_client, _pending_approval(operator_client, t1))
        # phase VERIFYING (verifier stays stopped -- task 1 cannot leave VERIFYING)
        _wait_status(operator_client, t1, {"VERIFYING"}, timeout=60)
        ids["t5"] = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        _assert_pending_queue(operator_client, ids["t5"], pos=2)  # t4 is queued ahead of it
        assert _get(operator_client, ids["t4"])["status"] == "PENDING", "claimed while a slot was busy"
        kill.start("verifier")
        kill.wait_running("verifier")
        assert _wait_terminal(operator_client, t1)["status"] == "SUCCEEDED"
        # the next claim takes the queue head (t4, the earlier still-queued probe), and only now
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if _get(operator_client, ids["t4"])["status"] != "PENDING":
                break
            assert _get(operator_client, ids["t5"])["status"] == "PENDING", "two tasks active at once"
            time.sleep(0.2)
        else:
            raise AssertionError(f"queue head t4 was never claimed after t1 went terminal: {_get(operator_client, ids['t4'])}")
        assert _get(operator_client, ids["t5"])["status"] == "PENDING"
        _cancel(operator_client, ids["t4"], ids["t5"])
        rows = sqlx("owner")(
            "SELECT status FROM tasks WHERE id = ANY(%s)", [[str(v) for v in ids.values()]]
        )
        assert sorted(r["status"] for r in rows) == ["CANCELLED", "CANCELLED", "CANCELLED", "CANCELLED", "SUCCEEDED"]
    finally:
        if not kill.running("verifier"):
            kill.start("verifier")
            kill.wait_running("verifier")


def _assert_pending_queue(client: httpx.Client, task_id: uuid.UUID, pos: int = 1) -> None:
    """The submitted task must be visible as PENDING at rank ``pos`` and must not slip into RUNNING."""
    t = _get(client, task_id)
    assert t["status"] == "PENDING" and t["queue_position"] == pos, t
    time.sleep(1.5)  # a scheduler tick is 200 ms; a claimed task would be RUNNING well inside this window
    t = _get(client, task_id)
    assert t["status"] == "PENDING" and t["queue_position"] == pos, f"queued task escaped while the slot was busy: {t}"


@pytest.mark.tc("TC-15.1")
def test_151_two_operators_context_handoff(operator_client: httpx.Client, stack, edge_url, _origin, sp, tap, sqlx):
    """Second operator's task waits, the scheduler deletes the leftover context (before the claim), then isolates."""
    sp.use("EXIST")
    if not sqlx("owner")("SELECT 1 AS x FROM users WHERE username = 'oscar'"):
        stack.run(
            "run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "create-user", "oscar",
            "--role", "operator", "--password-stdin", input=stack.env["BP_TEST_OPERATOR_PASSWORD"] + "\n",
        )
    b = httpx.Client(base_url=edge_url, headers={"Origin": _origin}, timeout=30)
    r = b.post("/api/auth/login", json={"username": "oscar", "password": stack.env["BP_TEST_OPERATOR_PASSWORD"]})
    assert r.status_code == 200, r.text
    b.csrf_token = r.json()["csrf_token"]  # type: ignore[attr-defined]
    try:
        tap.clear()
        t1 = uuid.UUID(_submit(operator_client, EXIST_INSTR).json()["id"])
        _wait_status(operator_client, t1, {"RUNNING"})
        t2 = uuid.UUID(_submit(b, "Create a new customer Gamma Wind, a job tune-up for that customer").json()["id"])
        assert _get(b, t2)["status"] == "PENDING"
        final = _approve_run(operator_client, t1)
        assert final["status"] == "SUCCEEDED", final
        _wait_status(b, t2, {"RUNNING"})
        # the handoff deletes task 1's leftover context BEFORE task 2's context is created; poll the
        # TAP for task 2's create POST (request-body task_id tells the two creates apart) and order-check.
        deadline = time.monotonic() + 60
        while True:
            if time.monotonic() > deadline:
                raise AssertionError("task 2 never created its context")
            recs = tap.records()
            dels = [i for i, r in enumerate(recs) if r["method"] == "DELETE" and r["path"] == f"/v1/contexts/{t1}"]
            creates = [
                i
                for i, r in enumerate(recs)
                if r["method"] == "POST" and r["path"] == "/v1/contexts" and str(t2) in (r.get("request_body") or "")
            ]
            if creates:
                assert dels, "task 2 claimed while task 1's context was never deleted"
                assert dels[0] < creates[0], f"claim happened before the leftover DELETE: dels={dels} create={creates}"
                break
            time.sleep(0.25)
        # isolation: task 1 keeps its two records and its two approved approvals; task 2 (a different
        # customer, customer scope) created nothing, shares no record ids, and consumed nothing.
        t1_rows = sqlx("owner")(
            "SELECT (SELECT count(*) FROM task_records WHERE task_id = %s) AS recs, "
            "(SELECT count(*) FROM approvals WHERE task_id = %s AND status = 'approved') AS appr",
            [str(t1), str(t1)],
        )[0]
        assert t1_rows["recs"] == 2 and t1_rows["appr"] == 2, t1_rows
        n2 = sqlx("owner")(
            "SELECT (SELECT count(*) FROM task_records WHERE task_id = %s) AS recs, "
            "(SELECT count(*) FROM approvals WHERE task_id = %s) AS appr, "
            "(SELECT count(*) FROM task_records r WHERE r.task_id = %s AND (r.kind, r.record_id) IN "
            "(SELECT kind, record_id FROM task_records WHERE task_id = %s)) AS shared",
            [str(t2), str(t2), str(t2), str(t1)],
        )[0]
        _cancel(b, t2)
        assert n2["recs"] == 0 and n2["appr"] == 0 and n2["shared"] == 0, n2
    finally:
        b.close()


@pytest.mark.tc("TC-15.2")
def test_152_three_tasks_strict_fifo(operator_client: httpx.Client, sp, sqlx):
    """Three queued tasks start in created_at order and never overlap."""
    sp.use("CUST")
    ids = [uuid.UUID(_submit(operator_client, f"find or create customer Beta Heating #{i}").json()["id"]) for i in range(3)]
    finals = []
    for tid in ids:
        t = _approve_run(operator_client, tid)
        finals.append(t["status"])
    assert finals[0] == "SUCCEEDED", finals
    # order and non-overlap, proved from the durable timestamps (a live poll could race the
    # scheduler's next claim that fires the moment a task goes terminal): B never started before A ended
    rows = sqlx("owner")(
        "SELECT id, started_at, finished_at FROM tasks WHERE id = ANY(%s) ORDER BY created_at, id",
        [[str(i) for i in ids]],
    )
    assert [r["id"] for r in rows] == [str(i) for i in ids]  # rows returned in created order
    assert all(r["started_at"] and r["finished_at"] for r in rows), rows
    for a, b in zip(rows, rows[1:], strict=False):
        assert b["started_at"] >= a["finished_at"], f"tasks overlapped: {a} / {b}"


@pytest.mark.tc("TC-15.3")
def test_153_twenty_concurrent_same_key(operator_client: httpx.Client, sp, sqlx):
    """20 simultaneous submits with one Idempotency-Key: one task row, 19 replays, one task.created."""
    sp.use("CUST")
    key = "11111111-2222-3333-4444-555555555555"

    def go(_: int) -> httpx.Response:
        return _submit(operator_client, "find or create customer Beta Heating", **{"Idempotency-Key": key})

    with ThreadPoolExecutor(max_workers=20) as ex:
        responses = list(ex.map(go, range(20)))
    created = [r for r in responses if r.status_code == 201]
    replays = [r for r in responses if r.status_code == 200]
    assert len(created) == 1 and len(replays) == 19, [(r.status_code, r.text[:120]) for r in responses]
    assert all(r.headers.get("Idempotent-Replay") == "true" for r in replays)
    assert all(r.json()["id"] == created[0].json()["id"] for r in replays)
    tid = uuid.UUID(created[0].json()["id"])
    assert sqlx("owner")("SELECT count(*) AS n FROM tasks")[0]["n"] == 1
    evs = sqlx("owner")(
        "SELECT event_type, count(*) AS n FROM audit_events WHERE task_id = %s GROUP BY event_type", [str(tid)]
    )
    by_type = {e["event_type"]: e["n"] for e in evs}
    # one creation; every replay audits its own suppression (TC-2.4's single-replay rule under 20-way load)
    assert by_type.get("task.created") == 1 and by_type.get("task.duplicate_suppressed") == 19, by_type
    _cancel(operator_client, tid)


@pytest.mark.tc("TC-15.4")
def test_154_identical_instruction_twice_no_key(operator_client: httpx.Client, sp, kill, sqlx, mock_url, stack):
    """No key means two tasks; the second finds (not re-creates) the first's customer and approves its own job+invoice.

    Task 1 is pinned in VERIFYING (verifier stopped) while the script switches: ``tasks_one_active_per_profile``
    keeps task 2 PENDING across the switch, so task 2's run is guaranteed to use the second-run script.
    """
    sp.use("NEW")
    kill.stop("verifier")
    try:
        before = _counts_before(mock_url, stack)
        t1 = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        t2 = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        assert t2 != t1 and _get(operator_client, t2)["status"] == "PENDING"  # no key -> two tasks, second queued
        _approve_to(operator_client, t1, "VERIFYING", timeout=180)
        assert _get(operator_client, t2)["status"] == "PENDING", "claimed while task 1 was still active"
        sp.use("NEW_SECOND")  # script tuned for a run against the now-existing customer
        kill.start("verifier")
        kill.wait_running("verifier")
        assert _wait_terminal(operator_client, t1)["status"] == "SUCCEEDED"
        final = _approve_run(operator_client, t2)
        assert final["status"] == "SUCCEEDED", (final["status"], final.get("failure_reason"))
        after = _counts_after(mock_url, stack)
        assert after["customers"] - before["customers"] == 1, "the second run must not create the customer"
        assert after["jobs"] - before["jobs"] == 2 and after["invoices"] - before["invoices"] == 2
        audit2 = sqlx("owner")(
            "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'system.find_customer'", [str(t2)]
        )
        assert len(audit2) == 1
        fc = json.loads(audit2[0]["payload"]) if isinstance(audit2[0]["payload"], str) else audit2[0]["payload"]
        assert fc["count"] == 1 and fc["decision"] == "reuse" and fc["customer_id"], fc
        dupes = sqlx("owner")(
            "SELECT count(*) AS n FROM audit_events WHERE event_type = 'task.duplicate_suppressed'"
        )[0]["n"]
        assert dupes == 0  # the negative half: no duplicate-task warning exists
        appr2 = sqlx("owner")(
            "SELECT count(*) AS n FROM approvals WHERE task_id = %s AND status = 'approved'", [str(t2)]
        )[0]["n"]
        assert appr2 == 2, "job and invoice of the second run each have their own approval"
    finally:
        if not kill.running("verifier"):
            kill.start("verifier")
            kill.wait_running("verifier")


@pytest.mark.tc("TC-15.5")
def test_155_two_queued_same_new_customer(operator_client: httpx.Client, sp, kill, sqlx, mock_url, stack):
    """Both queued at once; the second runs after the first finished and reuses its customer: exactly one exists."""
    sp.use("NEW")
    kill.stop("verifier")
    try:
        before = _counts_before(mock_url, stack)
        t1 = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        t2 = uuid.UUID(_submit(operator_client, NEW_INSTR).json()["id"])
        assert t2 != t1 and _get(operator_client, t2)["status"] == "PENDING"
        _approve_to(operator_client, t1, "VERIFYING", timeout=180)  # pinned: t2 cannot be claimed (DB index)
        assert _get(operator_client, t2)["status"] == "PENDING", "claimed while task 1 was still active"
        sp.use("NEW_SECOND")  # script tuned for a run against the now-existing customer
        kill.start("verifier")
        kill.wait_running("verifier")
        assert _wait_terminal(operator_client, t1)["status"] == "SUCCEEDED"
        assert _approve_run(operator_client, t2)["status"] == "SUCCEEDED"
        after = _counts_after(mock_url, stack)
        assert after["customers"] - before["customers"] == 1, (before, after)
        assert sqlx("owner")("SELECT count(*) AS n FROM task_records WHERE kind = 'customer'")[0]["n"] == 1
    finally:
        if not kill.running("verifier"):
            kill.start("verifier")
            kill.wait_running("verifier")


def _counts_before(mock_url: str, stack: Any) -> dict[str, Any]:
    return httpx.get(f"{mock_url}/__test__/counts", headers={"X-Test-Token": stack.env["MOCK_TEST_TOKEN"]}, timeout=30).json()


_counts_after = _counts_before
