# ruff: noqa: E501
"""TC-N.4 + TC-N.6 (plan S9, decision G-20): QA working budgets — measured, never failed.

Every leg records its number through ``soft_budget``: over budget is a pass with a ``budget_breach``
warning, not a red test (G-20 — these budgets are QA-proposed, not ratified PRD requirements). The TC-N.4
legs: sanitizer on a 400-element page (300 ms p95), ``validate_action`` per action (5 ms p95), policy
``classify`` (1 ms p95), ``audit_append`` under 8 concurrent writers (20 ms p95), ``/ready`` (200 ms p95),
``GET /api/tasks`` with 10 000 tasks (300 ms p95), verification of 3 records (5 s), and the scripted happy
path excluding approval waits (90 s). The TC-N.6 legs: 10 000 seeded terminal tasks (list pagination and
the steps endpoint) and 1 000 000 seeded audit events streamed through ``GET /api/audit/export`` with api
RSS sampled during the stream (growth < 200 MB) and exact counts.

Seeded audit rows are removed in the same test: ``audit_events`` is append-only behind an ``ENABLE ALWAYS``
trigger, so the cleanup temporarily DISABLEs the mutation triggers as the postgres superuser (the
application roles can never do this — the grants are already revoked), deletes only its own chain, and
re-arms the triggers exactly as migration 0002 created them.

Deviation note (report): the export endpoint returns "the whole filtered set as a JSON array" (audit.py) —
true streaming would be a server-side change outside this slice, so the RSS leg measures what the current
implementation costs at 1 000 000 events and records an exception if it exceeds 200 MB (exactly the
"recorded exception" outcome G-20 allows).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from typing import Any

import httpx
import pytest
from browserpilot.contracts.actions import Click
from browserpilot.contracts.params import CustomerParams, TaskParams, TaskScope
from browserpilot.domain.allowlist import Allowlist
from browserpilot.domain.policy import FindCustomerResult, PlanState, classify
from browserpilot.domain.validation import validate_action
from browserpilot.worker.sanitizer.extract import build_snapshot
from browserpilot.worker.sanitizer.mask import Masker

from tests.fixtures.plugins.base import Stack, _logged_in, _sqlx_run, _to_dollar
from tests.fixtures.plugins.tc_marker import soft_budget
from tests.integration.scan import runner
from tests.unit._factories import ctx, profile, snapshot

pytestmark = [pytest.mark.tc("TC-N.4")]

ORIGIN = "http://mock-app:8081"
API_LOCAL = "http://127.0.0.1:8000"  # the uvicorn bind inside the api container (compose command)
_LIST_SEED = "TC-N.4 list seed "
_N6_EVENTS = 1_000_000
# 25k-row chunks (was 50k): a single docker-exec psql must stay well inside the raised 900 s
# timeout even when the 16 GB host is under swap pressure (the full-leg red was a SIGKILL on a
# 50k chunk exec — infra memory, not product — see the release-run deviations note).
_N6_CHUNK = 25_000


def _p95(samples: list[float]) -> float:
    assert samples
    s = sorted(samples)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


# --------------------------------------------------------------------------- TC-N.4: in-process legs


@pytest.mark.con
def test_sanitizer_400_element_page() -> None:
    raw = {
        "page": {"path": "/app/x", "query": [], "title": "t"},
        "nodes": [{"kind": "text", "text": f"row {i} — value {i * i}"} for i in range(400)],
        "truncated": False,
    }
    al = Allowlist.build(ORIGIN, ["/app/"])
    first = build_snapshot(raw, seq=1, allowlist=al, masker=Masker([]))
    assert len(first.nodes) == 400
    lat: list[float] = []
    for _ in range(50):
        t0 = time.perf_counter()
        build_snapshot(raw, seq=1, allowlist=al, masker=Masker([]))
        lat.append(time.perf_counter() - t0)
    soft_budget("TC-N.4", "sanitizer-400-elements-p95-ms", _p95(lat) * 1000, 300.0)


@pytest.mark.con
def test_validation_per_action() -> None:
    parsed = {"action": {"type": "click", "target": "s7e5"}}
    c = ctx()
    assert validate_action(parsed, c).result == "valid"
    lat = []
    for _ in range(2000):
        t0 = time.perf_counter()
        validate_action(parsed, c)
        lat.append(time.perf_counter() - t0)
    soft_budget("TC-N.4", "validate-action-p95-ms", _p95(lat) * 1000, 5.0)


@pytest.mark.con
def test_policy_classify() -> None:
    params = TaskParams(
        scope=TaskScope.CUSTOMER,
        customer=CustomerParams(name="Beta Heating", name_normalized="beta heating"),
    )
    action, snap, prof, plan = Click(type="click", target="s7e5"), snapshot(), profile(), PlanState(
        find_customer=FindCustomerResult(count=0)
    )
    assert classify(action, snap, prof, params, plan, []).klass == "sensitive"
    lat = []
    for _ in range(1000):
        t0 = time.perf_counter()
        classify(action, snap, prof, params, plan, [])
        lat.append(time.perf_counter() - t0)
    soft_budget("TC-N.4", "policy-classify-p95-ms", _p95(lat) * 1000, 1.0)


def test_audit_append_8_concurrent_writers(sqlx: Any) -> None:
    # p_task NULL: task_id references tasks(id); chain-standalone writes are the established
    # idiom in this module (see test_audit_export_1m_events) and exercise the same insert path.
    stmt = (
        "SELECT jsonb_agg(round((extract(epoch from (clock_timestamp() - s.t0)) * 1000)::numeric, 4))"
        " FROM (SELECT g, clock_timestamp() AS t0,"
        " public.audit_append(%s::uuid, NULL, NULL, 'system'::actor_type,"
        " 'task.params_extracted'::audit_event_type, jsonb_build_object('seed', g), NULL)"
        " FROM generate_series(1, 150) g) s"
    )
    samples: list[float] = []
    lock = threading.Lock()
    chains = [str(uuid.uuid4()) for _ in range(8)]

    def writer(chain: str) -> None:
        rows = sqlx("bp_orch")(stmt, [chain])
        with lock:
            samples.extend(rows[0][next(iter(rows[0]))])

    threads = [threading.Thread(target=writer, args=(c,)) for c in chains]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
        assert not t.is_alive()
    assert len(samples) == 8 * 150, len(samples)
    soft_budget("TC-N.4", "audit-append-8-writers-p95-ms", _p95(samples), 20.0)


def test_ready_latency(stack: Stack) -> None:
    probe = (
        "import json, time, urllib.request\n"
        "lat, errs = [], 0\n"
        f"for _ in range(200):\n"
        "    t0 = time.perf_counter()\n"
        f"    try:\n"
        f"        r = urllib.request.urlopen({API_LOCAL!r} + '/ready', timeout=10)\n"
        "        r.read()\n"
        "        assert r.status == 200, r.status\n"
        "    except Exception:\n"
        "        errs += 1\n"
        "    lat.append(time.perf_counter() - t0)\n"
        "print(json.dumps({'errs': errs, 'p95': sorted(lat)[int(0.95 * len(lat)) - 1]}))\n"
    )
    out = stack.run("exec", "-T", "api", "python", "-c", probe, timeout=120).stdout.strip()
    data = json.loads(out.splitlines()[-1])
    assert data["errs"] == 0, data
    soft_budget("TC-N.4", "ready-p95-ms", data["p95"] * 1000, 200.0)


@pytest.mark.tc("TC-N.6")
def test_list_tasks_10k_pagination(operator_client: httpx.Client, sqlx: Any, stack: Stack) -> None:
    # tasks_insert_guard (B2) only admits fresh PENDING rows, so the seed is a two-step walk:
    # insert PENDING, then move PENDING -> FAILED over the legal owner edge with a pre-browser
    # reason (tasks_guard allows INFRASTRUCTURE_UNAVAILABLE on that edge; finished_at is set by
    # the guard itself). Both statements share ONE transaction (_sqlx_run): the live intake loop
    # claims the oldest PENDING row with NULL params via FOR UPDATE SKIP LOCKED, so the locked
    # rows cannot be seen mid-flight and are already terminal at commit -- no provider traffic,
    # no scheduler interference. Terminal rows are what the QA scale leg needs.
    _sqlx_run(
        stack,
        "owner",
        [
            _to_dollar(
                "INSERT INTO tasks (instruction, target_profile, limits, created_by)"
                " SELECT %s || g, 'mock_business_app',"
                " '{\"max_steps\": 40, \"max_wall_clock_seconds\": 600,"
                " \"max_consecutive_failures\": 3, \"approval_timeout_seconds\": 1800}'::jsonb,"
                " (SELECT id FROM users WHERE username = 'olivia') FROM generate_series(1, 10000) g",
                [_LIST_SEED],
            ),
            _to_dollar(
                "UPDATE tasks SET status = 'FAILED', failure_reason = 'INFRASTRUCTURE_UNAVAILABLE'"
                " WHERE instruction LIKE %s",
                [_LIST_SEED + "%"],
            ),
        ],
    )
    try:
        lat: list[float] = []
        seen: set[str] = set()
        cursor: str | None = None
        pages = 0
        while pages < 60:  # bounded pagination walk: 10 000 / 200 = 50 pages
            params: dict[str, str] = {"limit": "200"}
            if cursor:
                params["cursor"] = cursor
            t0 = time.perf_counter()
            r = operator_client.get("/api/tasks", params=params, timeout=60)
            lat.append(time.perf_counter() - t0)
            assert r.status_code == 200, r.text[:200]
            body = r.json()
            items = body["items"]
            assert items, f"empty page {pages} with 10 000 seeded tasks"
            seen.update(i["id"] for i in items)
            cursor = body["next_cursor"]
            pages += 1
            if cursor is None:
                break
        assert len(seen) >= 10000, len(seen)
        soft_budget("TC-N.4", "list-tasks-10k-p95-ms", _p95(lat) * 1000, 300.0)
    finally:
        # tasks are never deletable through an application role (tasks_no_delete, ENABLE ALWAYS);
        # the seed removal uses the same postgres-superuser trigger-disable idiom as
        # test_audit_export_1m_events below, re-arming the guard exactly as migration 0003 created it.
        stack.run(
            "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "browserpilot", "-c",
            "ALTER TABLE tasks DISABLE TRIGGER tasks_no_delete_trg;"
            f" DELETE FROM tasks WHERE instruction LIKE '{_LIST_SEED}%';"
            " ALTER TABLE tasks ENABLE ALWAYS TRIGGER tasks_no_delete_trg;",
            check=False, timeout=600,
        )
        left = sqlx("owner")("SELECT count(*) AS n FROM tasks WHERE instruction LIKE %s", [_LIST_SEED + "%"])
        assert left[0]["n"] == 0, f"cleanup failed: {left}"


# --------------------------------------------------------------------------- shared scripted happy run


@pytest.fixture(scope="module")
def happy_run(stack: Stack, sp_state: Any, sqlx_factory: Any, _bp_users: None) -> dict[str, Any]:
    """One scripted NEW run (the module's timing substrate: verification, approvals, steps).

    The edge URL is resolved inline from ``stack`` rather than via the ``edge_url`` fixture: that
    fixture is deliberately function-scoped (a kill+start cycle re-publishes the container on a new
    Docker-assigned port), and a module-scoped fixture may not depend on a function-scoped one
    (ScopeMismatch at setup). This fixture never kills or restarts anything, so resolving the port
    once per module is correct.
    """
    sp_state.use("NEW")
    origin = stack.env.get("BP_API_PUBLIC_ORIGIN", "http://localhost:3000")
    service = os.environ.get("BP_EDGE_SERVICE", "frontend:3000")
    client = _logged_in("http://" + stack.host_port(service), origin, "olivia", stack.env["BP_TEST_OPERATOR_PASSWORD"])
    x = sqlx_factory("owner")
    try:
        t0 = time.monotonic()
        task_id = runner.run_new(client)
        wall = time.monotonic() - t0
        row = x("SELECT status, approval_wait_seconds, extract(epoch from (finished_at - created_at)) AS wall"
                " FROM tasks WHERE id = %s", [task_id])[0]
        assert row["status"] == "SUCCEEDED", row
        return {"task_id": task_id, "wall": wall, "row": row}
    finally:
        client.close()
        sp_state.restore()


def test_scripted_happy_path_excluding_approvals(happy_run: dict[str, Any]) -> None:
    row = happy_run["row"]
    excluding = float(row["wall"]) - float(row["approval_wait_seconds"])
    assert excluding > 0, row
    soft_budget("TC-N.4", "happy-path-excluding-approvals-s", excluding, 90.0)


def test_verification_of_3_records(happy_run: dict[str, Any], sqlx_factory: Any) -> None:
    # sqlx_factory, not sqlx: the sqlx fixture depends on bp_base, whose per-test TRUNCATE would wipe
    # the module-scoped happy_run's rows before this test can read them (task 404 -> IndexError).
    dur = sqlx_factory("owner")(
        "SELECT extract(epoch from (finished_at - verifying_started_at)) AS s FROM tasks WHERE id = %s",
        [happy_run["task_id"]],
    )[0]["s"]
    assert dur is not None
    soft_budget("TC-N.4", "verification-3-records-s", float(dur), 5.0)
    reports = sqlx_factory("owner")(
        "SELECT checks FROM verification_reports WHERE task_id = %s ORDER BY id DESC LIMIT 1",
        [happy_run["task_id"]],
    )
    assert reports, happy_run["task_id"]
    kinds = {c["record"] for c in reports[0]["checks"]}
    assert {"customer", "job", "invoice"} <= kinds, kinds


# --------------------------------------------------------------------------- TC-N.6: scale legs


def _mem_mb(text: str) -> float:
    # docker stats MemUsage looks like "250MiB / 1GiB" — parse the usage side only
    lhs = text.strip().split("/")[0].strip()
    m = re.fullmatch(r"([\d.]+)\s*([KMGT]?)i?B?", lhs)
    assert m, lhs
    return float(m.group(1)) * {"": 1 / 1048576, "K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0**2}[m.group(2)]


def test_steps_endpoint_under_scale(
    happy_run: dict[str, Any], sqlx_factory: Any, stack: Stack, edge_url: str, _origin: str
) -> None:
    # same fixture discipline as test_verification_of_3_records: no bp_base-dependent fixture may enter a
    # happy_run consumer (per-test TRUNCATE wipes the run), so the client is opened here like happy_run's.
    x = sqlx_factory("owner")
    n = x("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [happy_run["task_id"]])[0]["n"]
    assert n > 0, happy_run["task_id"]
    client = _logged_in(edge_url, _origin, "olivia", stack.env["BP_TEST_OPERATOR_PASSWORD"])
    try:
        t0 = time.perf_counter()
        r = client.get(f"/api/tasks/{happy_run['task_id']}/steps", params={"limit": "200"}, timeout=60)
        assert r.status_code == 200, r.text[:200]
        assert len(r.json()["items"]) == n
        assert time.perf_counter() - t0 < 5.0
    finally:
        client.close()


@pytest.mark.tc("TC-N.6")
def test_audit_export_1m_events(
    stack: Stack, sqlx: Any, edge_url: str, _origin: str, _bp_users: None
) -> None:
    chain = str(uuid.uuid4())
    seed = (
        "SELECT count(*) AS n FROM (SELECT public.audit_write(%s::uuid, %s::uuid, NULL,"
        " 'system'::actor_type, 'task.duplicate_suppressed'::audit_event_type,"
        " jsonb_build_object('seed', g), NULL) FROM generate_series(%s::int, %s::int) g) q"
    )
    armed = (
        "ALTER TABLE audit_events ENABLE ALWAYS TRIGGER audit_no_update_delete;"
        " ALTER TABLE audit_chains ENABLE ALWAYS TRIGGER audit_chains_write_guard;"
        " ALTER TABLE tasks ENABLE ALWAYS TRIGGER tasks_no_delete_trg;"
    )
    # audit_events.task_id is an FK to tasks and GET /api/audit/export filters BY task_id, so the
    # 1 000 000 events must hang off a real terminal task whose id IS the chain UUID (which is what
    # the audit_task_chain CHECK requires for a non-NULL task_id). Seeded with the same one-
    # transaction PENDING->FAILED walk as the pagination leg so intake never sees it.
    _sqlx_run(
        stack,
        "owner",
        [
            _to_dollar(
                "INSERT INTO tasks (id, instruction, target_profile, limits, created_by)"
                " VALUES (%s::uuid, %s || 'export seed', 'mock_business_app',"
                " '{\"max_steps\": 40, \"max_wall_clock_seconds\": 600,"
                " \"max_consecutive_failures\": 3, \"approval_timeout_seconds\": 1800}'::jsonb,"
                " (SELECT id FROM users WHERE username = 'olivia'))",
                [chain, _LIST_SEED],
            ),
            _to_dollar(
                "UPDATE tasks SET status = 'FAILED', failure_reason = 'INFRASTRUCTURE_UNAVAILABLE'"
                " WHERE id = %s::uuid",
                [chain],
            ),
        ],
    )
    try:
        done = 0
        for _ in range(_N6_EVENTS // _N6_CHUNK):
            n = sqlx("owner")(seed, [chain, chain, done + 1, done + _N6_CHUNK], timeout=900)[0]["n"]
            assert n == _N6_CHUNK, n
            done += n
        assert done == _N6_EVENTS, done

        def api_mem() -> float:
            return _mem_mb(stack.run("stats", "--no-stream", "--format", "{{.MemUsage}}", "api").stdout)

        before = api_mem()
        peak = before
        total = 0
        # fresh login NOW: the chained seed above outlasts BP_API_SESSION_IDLE_MINUTES=30,
        # so a fixture-session client would idle-expire and the export would answer 401; the stream
        # itself then sits well inside the 8 h absolute window and keeps the session non-idle.
        client = _logged_in(edge_url, _origin, "rita", stack.env["BP_TEST_AUDITOR_PASSWORD"])
        try:
            with client.stream(
                "GET", "/api/audit/export", params={"task_id": chain}, timeout=httpx.Timeout(1800)
            ) as r:
                assert r.status_code == 200, r
                total = int(r.headers["x-total-events"])
                for i, _chunk in enumerate(r.iter_raw()):
                    if i % 32 == 0:
                        peak = max(peak, api_mem())
        finally:
            client.close()
        assert total == _N6_EVENTS, total
        soft_budget("TC-N.6", "api-rss-growth-export-mb", peak - before, 200.0)
    finally:
        stack.run(
            "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "browserpilot", "-c",
            "ALTER TABLE audit_events DISABLE TRIGGER audit_no_update_delete;"
            " ALTER TABLE audit_chains DISABLE TRIGGER audit_chains_write_guard;"
            " ALTER TABLE tasks DISABLE TRIGGER tasks_no_delete_trg;"
            f" DELETE FROM audit_events WHERE chain_id = '{chain}';"
            f" DELETE FROM audit_chains WHERE chain_id = '{chain}';"
            # events first: audit_events.task_id references tasks(id) ON DELETE RESTRICT
            f" DELETE FROM tasks WHERE id = '{chain}';" + armed,
            check=False, timeout=900,
        )
        left = sqlx("owner")("SELECT count(*) AS n FROM audit_events WHERE chain_id = %s", [chain])
        assert left[0]["n"] == 0, f"cleanup failed: {left}"
