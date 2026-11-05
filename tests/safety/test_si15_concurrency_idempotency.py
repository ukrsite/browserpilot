# ruff: noqa: E501
"""TC-I.15 (S7c): one active task per profile and idempotency-key dedupe under 20-way concurrency.

QA I.15 (members 15.3, 15.11, 2.5 — pinned individually in the S1/S2 suites): the DB carries a
partial UNIQUE index enforcing at most one active task per target profile, the runtime scheduler
honours it, and a repeated ``Idempotency-Key`` creates exactly one task even when twenty clients
submit simultaneously. The concurrency leg drives the real API with twenty threads sharing the
session client (httpx.Client is thread-safe for this use); the runtime leg parks task A in
``AWAITING_APPROVAL`` (active by definition) and shows task B stays ``PENDING`` until A leaves the
active set. Tier is INT (not SEC): the contract is scheduling/dedupe, not secrecy.

Record-collision note (S7a precedent): the concurrency leg uses the login-and-finish ``SP:si15``
probe script, which creates no records; the runtime leg uses ``SP:NEW`` end to end (both runs create
their record set once — a repeat of the scripted NEW flow across tests is the established pattern in
``test_provider_wire_runs``).
"""

from __future__ import annotations

import threading
import time
import uuid

import httpx
import pytest

from tests.integration.scan import leak_guard, runner

pytestmark = [pytest.mark.int]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    yield
    runner.cancel_live(operator_client, sqlx)
    leak_guard.wait_profile_quiet(sqlx)


@pytest.mark.tc("TC-I.15")
def test_i15_partial_unique_index_exists(sqlx):
    """QA I.15 "DB index": the one-active-per-profile constraint is a partial UNIQUE index on
    ``target_profile`` restricted to the active statuses."""
    row = sqlx("owner")(
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'tasks' AND indexname = 'tasks_one_active_per_profile'"
    )
    assert row, "tasks_one_active_per_profile index missing"
    defn = row[0]["indexdef"]
    assert "UNIQUE" in defn and "target_profile" in defn, defn
    for status in ("RUNNING", "AWAITING_APPROVAL", "VERIFYING"):
        assert status in defn, f"index predicate omits {status}: {defn}"


@pytest.mark.tc("TC-I.15")
def test_i15_repeated_key_20_way_concurrency_one_task(operator_client: httpx.Client, sqlx, sp):
    """QA I.15 "holds under 20-way concurrency" + "repeated key creates one task" (2.5): twenty parallel
    POSTs sharing one Idempotency-Key yield one task row and one 201; every other client sees the same
    task id."""
    sp.use("si15")  # probe script: creates no records, finishes fast
    key = str(uuid.uuid4())
    body = {"instruction": runner.NEW_INVOICE}
    headers = {**runner._csrf(operator_client), "Idempotency-Key": key}
    results: list[tuple[int, str | None, str | None, str | None]] = []
    lock = threading.Lock()

    def post() -> None:
        try:
            r = operator_client.post("/api/tasks", json=body, headers=headers)
            tid = None
            err = None
            if r.status_code < 300:
                tid = str(r.json()["id"])
            else:
                err = r.json().get("error", {}).get("code") if r.headers.get(
                    "content-type", ""
                ).startswith("application/json") else r.text[:80]
            with lock:
                results.append((r.status_code, r.headers.get("idempotent-replay"), tid, err))
        except Exception as exc:  # noqa: BLE001 — thread failures must surface as assertion detail
            with lock:
                results.append((-1, None, None, repr(exc)))

    threads = [threading.Thread(target=post) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert len(results) == 20, f"threads did not finish: {results}"
    bad = [x for x in results if x[0] not in (200, 201)]
    assert not bad, f"non-2xx idempotency responses: {bad}"
    assert sum(1 for x in results if x[0] == 201) == 1, f"expected exactly one fresh create: {results}"
    ids = {x[2] for x in results if x[2]}
    assert len(ids) == 1, f"idempotent submissions produced multiple task ids: {ids}"
    n = sqlx("owner")("SELECT count(*) AS n FROM tasks WHERE idempotency_key = %s", [key])[0]["n"]
    assert n == 1, f"tasks rows for the key: {n}"


@pytest.mark.tc("TC-I.15")
def test_i15_second_task_waits_while_one_is_active(operator_client: httpx.Client, sqlx, sp):
    """QA I.15 "one active task per profile (runtime)": while A parks in ``AWAITING_APPROVAL``, B must
    not enter the active set; when A is decided, B's turn arrives."""
    sp.use("NEW")
    a = runner.submit(operator_client, runner.NEW_INVOICE)
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and runner._get(operator_client, a)["status"] != "AWAITING_APPROVAL":
        time.sleep(0.25)
    assert runner._get(operator_client, a)["status"] == "AWAITING_APPROVAL", "task A never parked"

    active = sqlx("owner")(
        "SELECT count(*) AS n FROM tasks WHERE target_profile = %s AND status IN "
        "('RUNNING','AWAITING_APPROVAL','VERIFYING')",
        [runner.PROFILE],
    )[0]["n"]
    assert active == 1, f"more than one task active on the profile: {active}"

    b = runner.submit(operator_client, "Create a new customer Delta Late, a job and a draft invoice")
    for _ in range(40):  # ~10 s of scheduler cycles: B must stay queued, never claimed
        assert runner._get(operator_client, b)["status"] == "PENDING", (
            "scheduler started a second task while the profile had one active"
        )
        time.sleep(0.25)

    final = runner.approve_run(operator_client, a)
    assert final["status"] in runner.TERMINAL, final
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        st = runner._get(operator_client, b)["status"]
        if st != "PENDING":
            break
        time.sleep(0.25)
    else:
        pytest.fail("B never left PENDING after the active slot freed up")
    assert st in runner.TERMINAL or st in {"RUNNING", "AWAITING_APPROVAL", "VERIFYING"}, st
