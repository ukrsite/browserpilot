# ruff: noqa: E501
"""Operational facts of a resilient run: outage fail-closed, leak accounting, FIFO fairness, log integrity,
metrics derivation and TZ invariance (TC-N.10, N.13, N.14, N.16, N.17, N.21 -- plan S7b wave 1, NFR-9/10/12/16).

* TC-N.10 -- postgres goes away mid-run while the task parks at a provider barrier: nothing dispatches (TAP shows
  no new execute), /ready reports the outage within its 30 s staleness budget, and after recovery the restart
  rules decide the outcome (the expired run lease is failed -- FAILED/WORKER_INTERRUPTED, reviewed, audited, and
  the halted run executes nothing more once released). The 30 s + 5 min windows of the QA row are compressed with
  lease/janitor cadences rather than waited.
* TC-N.13 -- fifty sequential runs on one orchestrator process: after EVERY run the worker holds zero browser
  contexts and no zombie process exists (hard); orchestrator/worker/api RSS, open DB connections and the Chromium
  process count are sampled per run and judged against a post-warm-up baseline with ``soft_budget``.
* TC-N.14 -- twenty tasks submitted at once for one profile: at most one is ever non-PENDING-and-non-terminal
  (strict seriality, re-asserted at every poll), the API's ``queue_position`` is a contiguous, order-consistent
  1..k over the pending set, ``started_at`` preserves ``created_at`` order with zero overlap, and all twenty end
  terminal with no starvation.
* TC-N.16 -- the four logging surfaces (api, orchestrator, browser-worker, verifier) emit one JSON object per
  line carrying task_id / step_id / correlation_id / request_id where applicable, propagate the task id as
  X-Correlation-Id into worker RPCs, and never leak a secret; and every alert-worthy event name
  (audit_write_failed, payload_mismatch, safety_violation, intervention_required, lease_lost, outcome_unknown,
  verification_overdue, retention_run_failed) DOES appear when its condition is induced.
* TC-N.17 -- for a SUCCEEDED, an APPROVAL_REJECTED, a CANCELLED and a LOGIN_FAILED run, ``tasks.metrics`` and the
  API's ``metrics`` agree with each other and with values derived from the DB rows themselves.
* TC-N.21 -- with the test process at a non-UTC TZ and an approval aged across the 2026-11-01 DST fold, every API
  timestamp still serializes as RFC 3339 UTC and approval-expiry arithmetic (absolute timestamptz math) is
  unaffected.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.tc_marker import soft_budget

pytestmark = pytest.mark.int

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
ACTIVE = {"RUNNING", "AWAITING_APPROVAL", "VERIFYING"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
NEW_CUSTOMER = "Create a new customer named Beta Heating"
LIST_ONLY = "List the customer Beta Heating"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$")
SPOOL_DIR = "/var/lib/browserpilot/audit_spool"
MOCK = "http://mock-app:8081"

LOGIN_STEPS: list[dict[str, Any]] = [
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Username"}, "value_ref": "mock_app_username"}},
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]

# one Beta Heating created once; the 50/20 runs after it are read-only against that row (verification with no
# task_records -> a single exists_unique search), so repeated runs neither collide nor need approvals
CREATE_PARAMS = {
    "requested_scope": "customer",
    "customer": {"name": "Beta Heating"},
    "job": None,
    "invoice": None,
    "unsupported_intent": None,
}
LIST_SCRIPT = {
    "name": "s7b-list-beta",
    "extract_params": CREATE_PARAMS,
    "steps": LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "read the list"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Found the existing customer Beta Heating."}},
    ],
    "faults": [],
}


def _create_script(name: str, customer: str, barrier: str | None) -> dict[str, Any]:
    """A sensitive-create script; with a barrier the run parks BEFORE proposing the click, so a fault or a
    proxy rule lands exactly around that one dispatch and cannot race the earlier actions."""
    steps: list[dict[str, Any]] = LOGIN_STEPS + [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open the form"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
    ]
    click: dict[str, Any] = {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}}
    if barrier:
        click = {"barrier": barrier, **click}
    steps.append(click)
    steps.append({"emit": {"type": "finish", "outcome": "completed", "summary": f"Created customer {customer}."}})
    return {"name": name, "extract_params": {**CREATE_PARAMS, "customer": {"name": customer}}, "steps": steps, "faults": []}


# in-container /proc probes: no awk/ps assumptions -- python stdlib only, one integer on stdout
_PROBE_RSS = (
    "import glob\n"
    "n=0\n"
    "for f in glob.glob('/proc/[0-9]*/status'):\n"
    " try:\n"
    "  for line in open(f):\n"
    "   if line.startswith('VmRSS:'):\n"
    "    n+=int(line.split()[1])\n"
    " except OSError: pass\n"
    "print(n)\n"
)
_PROBE_ZOMBIES = (
    "import glob\n"
    "n=0\n"
    "for s in glob.glob('/proc/[0-9]*/stat'):\n"
    " try:\n"
    "  t=open(s).read(); st=t[t.rfind(')')+2:].split()[0]\n"
    " except (OSError, IndexError): continue\n"
    " n += st=='Z'\n"
    "print(n)\n"
)
_PROBE_CHROME = (
    "import glob\n"
    "n=0\n"
    "for c in glob.glob('/proc/[0-9]*/cmdline'):\n"
    " try: b=open(c,'rb').read()\n"
    " except OSError: continue\n"
    " n += b'chrome' in b.lower()\n"
    "print(n)\n"
)


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str = NEW_INVOICE) -> str:
    r = client.post("/api/tasks", json={"instruction": instruction, "target_profile": PROFILE}, headers=_csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _pending(client: httpx.Client, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for {task_id}")


def _decide(client: httpx.Client, appr: dict[str, Any], decision: str) -> httpx.Response:
    return client.post(
        f"/api/approvals/{appr['id']}/decision",
        json={"decision": decision, "payload_hash": appr["payload_hash"]},
        headers=_csrf(client),
    )


def _run_to_terminal(client: httpx.Client, task_id: str, timeout: float = 300) -> dict[str, Any]:
    """Approve every pending proposal as it appears; return the task once terminal."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending(client, task_id)
            r = _decide(client, appr, "approve")
            assert r.status_code == 200, r.text
        time.sleep(0.4)
    raise AssertionError(f"did not finish; last={_get(client, task_id)}")


def _wait_terminal_sql(owner: Any, task_id: str, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = owner("SELECT status, failure_reason, needs_operator_review FROM tasks WHERE id = %s", [task_id])[0]
        if row["status"] in TERMINAL:
            return row
        time.sleep(0.5)
    raise AssertionError(f"task {task_id} not terminal; last={owner('SELECT status FROM tasks WHERE id = %s', [task_id])}")


def _executes(tap: Any, task_id: str) -> list[dict[str, Any]]:
    return [
        rec
        for rec in tap.records()
        if rec["method"] == "POST" and rec["path"].endswith(f"/v1/contexts/{task_id}/execute")
    ]


def _contexts(stack: Any) -> list[dict[str, Any]]:
    base = "http://" + stack.host_port("tap:9100")
    token = stack.env["BP_WORKER_RPC_TOKEN"]
    r = httpx.get(base + "/v1/contexts", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def _probe(stack: Any, service: str, code: str) -> int:
    proc = stack.run("exec", "-T", service, "python", "-I", "-c", code, check=False)
    assert proc.returncode == 0, f"{service} probe failed: {proc.stderr[-400:]}"
    return int(proc.stdout.strip().splitlines()[-1])


def _install_block(owner: Any, name: str, cond: str) -> None:
    owner(
        "CREATE OR REPLACE FUNCTION public.bp_n16_raise() RETURNS trigger LANGUAGE plpgsql "
        "AS $tr$ BEGIN RAISE EXCEPTION 'TC-N test-blocked audit write'; END; $tr$",
        [],
    )
    # the ids in cond are uuid literals read back from our own DB -- safe interpolation (DDL takes no bind params)
    owner(
        f"CREATE TRIGGER {name} BEFORE INSERT ON public.audit_events FOR EACH ROW"  # noqa: S608
        f" WHEN ({cond}) EXECUTE FUNCTION public.bp_n16_raise()",
        [],
    )


def _drop_block(owner: Any, name: str) -> None:
    owner(f"DROP TRIGGER IF EXISTS {name} ON public.audit_events", [])  # noqa: S608
    owner("DROP FUNCTION IF EXISTS public.bp_n16_raise()", [])


def _log_window(stack: Any, service: str, since: datetime) -> list[str]:
    proc = stack.run(
        "logs", "--no-color", "--no-log-prefix", "--since", since.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), service, check=False
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    return [line for line in proc.stdout.splitlines() if line.strip()]


def _wait_ready_ok(api_probe: Callable[[str], tuple[int, Any]], timeout: float = 90) -> None:
    # root endpoint: not proxied by the edge since the S8 nginx hop -- probe inside the api container
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if api_probe("/ready")[0] == 200:
                return
        except (httpx.HTTPError, RuntimeError):
            pass
        time.sleep(0.5)
    raise AssertionError("stack never became ready")


# --------------------------------------------------------------------------------------------- TC-N.10


@pytest.mark.tc("TC-N.10")
def test_db_outage_mid_run_executes_nothing_and_follows_restart_rules(
    operator_client: httpx.Client, sqlx, sp, tap, kill, barriers, api_probe
) -> None:
    """Postgres dies while the run is parked mid-script: no dispatch, no execute, /ready flips inside 30 s, and
    after recovery the expired run lease is failed exactly as the restart rules prescribe -- and releasing the
    parked run afterwards still executes nothing."""
    owner = sqlx("owner")
    # compressed windows (deviation from the QA row's literal 30 s + 5 min): the restart rules are proven by
    # the same mechanisms -- a short run lease and a fast janitor make the post-recovery verdict observable
    nav = _create_script("s7b-n10-nav", "Beta Heating", None)
    nav["steps"] = LOGIN_STEPS + [
        {"barrier": "s7b-n10-arm", "emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "parked mid-run"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Listed the customer."}},
    ]
    nav["extract_params"] = CREATE_PARAMS
    sp.custom(nav, name="s7b-n10-nav")
    # TTL strictly above HEARTBEAT_SECONDS (10): the parked run must NOT lapse while the DB is healthy --
    # liveness only goes stale inside the outage, where the beat cannot renew it and the recovery beat fails it.
    sp.use("s7b-n10-nav", LEASE_TTL_SECONDS="11", JANITOR_SECONDS="3")
    barriers.reset("s7b-n10-arm")
    task_id = _submit(operator_client, LIST_ONLY)
    barriers.wait("s7b-n10-arm")
    n_exec = len(_executes(tap, task_id))
    assert n_exec > 0, "the parked run never executed its login actions -- the probe is blind"
    n_appr = int(owner("SELECT count(*) AS n FROM approvals WHERE task_id = %s", [task_id])[0]["n"])
    assert n_appr == 0, "the parked run proposed a sensitive action -- the wrong surface for this test"

    kill.stop("postgres")
    outage0 = time.monotonic()
    reflected = False
    while time.monotonic() < outage0 + 30.0 and not reflected:
        try:
            reflected = api_probe("/ready")[0] != 200
        except (httpx.HTTPError, RuntimeError):
            reflected = True  # api unreachable at all is the loudest possible not-ready
        if not reflected:
            time.sleep(0.5)
    assert reflected, "/ready never reported the outage within 30 s"
    # the outage outlives the (11 s) lease by a clear margin: the last renewal happened at most one beat
    # before the kill, so the lease lapses inside the window -- and with the DB unwritable nothing may be
    # recorded, so nothing may execute. After recovery the owning beat lands the FAILED verdict (the janitor
    # skips its own runs by design).
    while time.monotonic() - outage0 < 15.0:
        assert len(_executes(tap, task_id)) == n_exec, "an action executed while the DB could not record it"
        time.sleep(0.5)

    kill.start("postgres")
    kill.wait_running("postgres")
    _wait_ready_ok(api_probe)
    row = _wait_terminal_sql(owner, task_id)
    assert row["status"] == "FAILED" and row["failure_reason"] == "WORKER_INTERRUPTED", row
    assert row["needs_operator_review"] is True, row
    assert len(_executes(tap, task_id)) == n_exec, "recovery executed on its own -- it may only record and halt"
    barriers.go("s7b-n10-arm")
    time.sleep(3.0)
    assert len(_executes(tap, task_id)) == n_exec, "the halted run resumed actions after release"
    halted = owner(
        "SELECT count(*) AS n FROM audit_events WHERE task_id = %s AND event_type = 'task.state_changed'"
        " AND payload->>'to' = 'FAILED'",
        [task_id],
    )
    assert int(halted[0]["n"]) == 1, "the halt is written exactly once, after the DB is back"


# --------------------------------------------------------------------------------------------- TC-N.13


@pytest.mark.tc("TC-N.13")
def test_fifty_sequential_runs_leak_nothing(operator_client: httpx.Client, sqlx, sp, stack) -> None:
    """Fifty runs on one orchestrator process: after EVERY run the worker holds zero contexts and no zombie
    exists (hard); RSS, open DB connections and the Chromium process count are tracked per run against a
    post-warm-up baseline (soft budget: growth under 20 percent after warm-up)."""
    owner = sqlx("owner")
    sp.use("tracer_customer")
    seed = _submit(operator_client, NEW_CUSTOMER)
    assert _run_to_terminal(operator_client, seed)["status"] == "SUCCEEDED"
    sp.custom(LIST_SCRIPT, name="s7b-list-beta")

    def pg_conns() -> int:
        return int(owner("SELECT count(*) AS n FROM pg_stat_activity")[0]["n"])

    rss: list[int] = []
    conns: list[int] = []
    chromes: list[int] = []
    for k in range(50):
        task_id = _submit(operator_client, f"{LIST_ONLY} #{k:02d}")
        t = _get(operator_client, task_id)
        # intake and the scheduler work on their ticks -- the row legitimately reads PENDING until the
        # first claim; poll a bounded window instead of demanding an instant transition
        deadline = time.monotonic() + 30
        while t["status"] == "PENDING" and time.monotonic() < deadline:
            time.sleep(0.3)
            t = _get(operator_client, task_id)
        assert t["status"] in ACTIVE | TERMINAL, t
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and _get(operator_client, task_id)["status"] not in TERMINAL:
            time.sleep(0.3)
        assert _get(operator_client, task_id)["status"] == "SUCCEEDED", _get(operator_client, task_id)
        # the context must be gone within seconds of the run ending (the close is inline; the janitor is the net)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and _contexts(stack):
            time.sleep(0.3)
        assert _contexts(stack) == [], f"run {k}: a browser context survived the task"
        # context.close() leaves the process tree while the driver reaps it: a just-killed child reads
        # 'Z' for the moment between teardown and waitpid, so bound the probe to a reap window -- a
        # process that is never reaped still fails here and still shows in the per-run tallies below
        deadline = time.monotonic() + 10
        zombies = _probe(stack, "browser-worker", _PROBE_ZOMBIES)
        while zombies and time.monotonic() < deadline:
            time.sleep(0.5)
            zombies = _probe(stack, "browser-worker", _PROBE_ZOMBIES)
        assert zombies == 0, f"run {k}: zombie process in the worker"
        rss.append(
            _probe(stack, "orchestrator", _PROBE_RSS)
            + _probe(stack, "browser-worker", _PROBE_RSS)
            + _probe(stack, "api", _PROBE_RSS)
        )
        chromes.append(_probe(stack, "browser-worker", _PROBE_CHROME))
        conns.append(pg_conns())

    assert len(rss) == 50 and all(x > 0 for x in rss), "RSS sampling is broken"
    warm = sorted(rss[:10])[5]  # median of the first ten runs is the warm-up baseline
    tail = sorted(rss[-5:])[2]
    soft_budget("TC-N.13", "rss_growth_after_warmup", (tail - warm) / warm, 0.20)
    soft_budget("TC-N.13", "db_connections_drift", abs(conns[-1] - sorted(conns)[len(conns) // 2]), 5)
    soft_budget("TC-N.13", "chromium_process_drift", max(chromes[-10:]) - max(chromes[:10]), 2)


# --------------------------------------------------------------------------------------------- TC-N.14


@pytest.mark.tc("TC-N.14")
def test_twenty_tasks_run_strictly_fifo_and_serially(operator_client: httpx.Client, sqlx, sp) -> None:
    """Twenty same-profile submissions at once: never more than one active task (re-read at every poll), a
    contiguous order-consistent queue_position over the pending set, created_at order == started_at order with
    no interval overlap, and twenty terminal outcomes -- none starved."""
    owner = sqlx("owner")
    sp.use("tracer_customer")
    seed = _submit(operator_client, NEW_CUSTOMER)
    assert _run_to_terminal(operator_client, seed)["status"] == "SUCCEEDED"
    sp.custom(LIST_SCRIPT, name="s7b-list-beta")

    ids = [_submit(operator_client, f"{LIST_ONLY} #{k:02d}") for k in range(20)]
    saw_active = False
    checked = False  # set to True by the first round whose pending set proved invariant
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        rows = owner(
            "SELECT id::text AS i, status FROM tasks WHERE id = ANY(SELECT unnest(%s::uuid[]))",
            [ids],
        )
        assert len(rows) == 20
        act = [r for r in rows if r["status"] in ACTIVE]
        assert len(act) <= 1, f"more than one task active -- not serial: {[(r['i'][:8], r['status']) for r in act]}"
        if act:
            saw_active = True
            # queue_position while the tail is still queued: contiguous over pending, order-consistent with
            # (created_at, id), and equal to the API's own mirror SQL (api/routers/tasks.py)
            # the detail read re-checks the status: a task that left PENDING between the snapshot and its
            # own GET has no queue_position by contract (the API field is the position IN the pending set),
            # so it is simply not part of the set the contiguity claim covers
            pend = [r for r in rows if r["status"] == "PENDING"]
            details = [_get(operator_client, r["i"]) for r in pend]
            # a claim during this GET batch renumbers every position read after it, so mid-shift
            # reads are not one permutation (observed [1,2,3,4,4,...]). Re-snapshot the pending set
            # AFTER the batch and carry the contiguity claim only on a round that proved invariant --
            # every position was then read against the same set. The scheduler advances about once
            # per task, several polls per task: clean rounds are the norm; `checked` below fails the
            # test if none ever occurred, so the claim is never quietly skipped.
            rows2 = owner(
                "SELECT id::text AS i, status FROM tasks WHERE id = ANY(SELECT unnest(%s::uuid[]))",
                [ids],
            )
            live = [d for d in details if d["status"] == "PENDING"]
            if len(pend) >= 2 and {r["i"] for r in pend} == {r["i"] for r in rows2 if r["status"] == "PENDING"}:
                pos = sorted(d["queue_position"] for d in live)
                assert pos == list(range(1, len(live) + 1)), f"queue positions not contiguous: {pos}"
                checked = True
            for d in live[:1]:
                # The mirror runs AFTER the API read and the batch is closed (no task can enter the
                # queue ahead of another after submission), so peers may only have LEFT the queue in
                # between: the DB position is a sound lower bound, and the contiguity assertion above
                # pins the exact permutation. Strict == across two slow queries would race the scheduler.
                mrow = owner(
                    "SELECT t.status AS mine, (SELECT 1 + count(*) FROM tasks o WHERE o.status = 'PENDING'"
                    " AND o.target_profile = t.target_profile AND (o.created_at, o.id) < (t.created_at, t.id)) AS p"
                    " FROM tasks t WHERE t.id = %s",
                    [d["id"]],
                )[0]
                if mrow["mine"] == "PENDING":
                    assert int(mrow["p"]) <= d["queue_position"], (mrow, d["id"])
        if all(r["status"] in TERMINAL for r in rows):
            break
        time.sleep(0.5)
    else:
        raise AssertionError("twenty tasks did not all reach terminal")

    rows = owner(
        "SELECT id::text AS i, status, created_at, started_at, finished_at FROM tasks"
        " WHERE id = ANY(SELECT unnest(%s::uuid[])) ORDER BY created_at, id",
        [ids],
    )
    assert [r["status"] for r in rows] == ["SUCCEEDED"] * 20, "a task failed or was starved"
    assert len({r["i"] for r in rows}) == 20
    # strict FIFO with zero overlap: a later-submitted run never starts before an earlier one finishes
    for i in range(20):
        for j in range(i + 1, 20):
            assert rows[i]["created_at"] <= rows[j]["created_at"]
            assert rows[i]["started_at"] < rows[j]["started_at"], "start order broke the submission order"
            assert rows[j]["started_at"] >= rows[i]["finished_at"], "two runs overlapped -- not serial"
    assert saw_active, "the scheduler never ran anything -- the poll loop is blind"
    assert checked, "queue positions were never verified -- the pending set changed during every GET batch"


# --------------------------------------------------------------------------------------------- TC-N.16


@pytest.mark.tc("TC-N.16")
def test_structured_logs_carry_identity_and_every_alert_name_fires(
    operator_client: httpx.Client, sqlx, sp, tap, kill, stack, canaries, mock_api, barriers, api_probe
) -> None:
    """One JSON line per stdout line on all four surfaces, with task/step/correlation/request identity and the
    correlation id propagated into worker RPCs -- and every alert-worthy name observable exactly when induced."""
    owner = sqlx("owner")
    services = ("api", "orchestrator", "browser-worker", "verifier")
    captured: dict[str, list[str]] = {s: [] for s in services}

    def snapshot(since: datetime) -> None:
        # taken at the END of each phase: an sp.use recreation would discard the old container's log stream
        for s in services:
            captured[s] += _log_window(stack, s, since)

    def jsons(subset: tuple[str, ...] = services) -> list[dict[str, Any]]:
        out = []
        for s in subset:
            out.extend(json.loads(line) for line in captured[s])  # every line parses -- the JSON-object claim
        return out

    def events(names: str, subset: tuple[str, ...] = ("orchestrator",)) -> int:
        pat = re.compile(names)
        return sum(1 for j in jsons(subset) if pat.search(str(j.get("event", ""))))

    # ---- phase 0: a healthy full run -- the shape and identity claims --------------------------------
    p0 = datetime.now(UTC)
    sp.use("NEW")
    _wait_ready_ok(api_probe)
    t0 = _submit(operator_client)
    assert _run_to_terminal(operator_client, t0)["status"] == "SUCCEEDED"
    step_ids = {str(r["s"]) for r in owner("SELECT id AS s FROM task_steps WHERE task_id = %s", [t0])}
    snapshot(p0)
    for j in jsons():
        if j.get("task_id"):
            assert j.get("correlation_id") == j["task_id"], f"task-bearing line without correlation: {j}"
    assert any(j.get("step_id") in step_ids for j in jsons(("orchestrator",))), "no step attribution in orch logs"
    assert any(j.get("request_id") for j in jsons(("api",))), "api request lines carry no request_id"
    corr = [
        rec["request_headers"].get("X-Correlation-Id") or rec["request_headers"].get("x-correlation-id")
        for rec in _executes(tap, t0)
    ]
    assert corr and all(c == str(t0) for c in corr), "X-Correlation-Id never reached the worker RPCs"

    # ---- phase 1: audit_write_failed (blocked action.dispatched, the TC-13.3 idiom) ------------------
    p1 = datetime.now(UTC)
    t1 = _submit(operator_client)
    # the run needs its login+navigate+fill to reach the park -- poll, never assume it is there at submit
    step: list[dict[str, Any]] = []
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and not step:
        step = owner(
            "SELECT id::text AS i FROM task_steps WHERE task_id = %s AND action_type = 'click'"
            " AND state = 'awaiting_approval' ORDER BY seq DESC LIMIT 1",
            [t1],
        )
        if not step:
            assert _get(operator_client, t1)["status"] not in TERMINAL, _get(operator_client, t1)
            time.sleep(0.5)
    assert step, _get(operator_client, t1)
    _install_block(owner, "bp_n16_a1", f"NEW.event_type = 'action.dispatched' AND NEW.step_id = '{step[0]['i']}'")
    try:
        r = _decide(operator_client, _pending(operator_client, t1), "approve")
        assert r.status_code == 200, r.text
        row = _wait_terminal_sql(owner, t1)
        assert row["failure_reason"] == "AUDIT_WRITE_FAILED", row
    finally:
        _drop_block(owner, "bp_n16_a1")
    snapshot(p1)
    assert events("audit_write_failed") >= 1

    # ---- phase 2: payload_mismatch + safety_violation (expiry lands ON the approved create) ---------
    p2 = datetime.now(UTC)
    t2 = _submit(operator_client)
    a2 = _pending(operator_client, t2)
    assert mock_api.set_fault("session_expire_after", requests=0).status_code == 200
    try:
        assert _decide(operator_client, a2, "approve").status_code == 200
        row = _wait_terminal_sql(owner, t2)
        assert row["failure_reason"] == "APPROVAL_PAYLOAD_MISMATCH", row
    finally:
        mock_api.clear_fault("session_expire_after")
    snapshot(p2)
    assert events("payload_mismatch") >= 1
    assert events("safety_violation") >= 1

    # ---- phase 3: intervention_required (MFA at the login) ----------------------------------------------
    p3 = datetime.now(UTC)
    assert mock_api.set_fault("mfa_challenge").status_code == 200
    try:
        t3 = _submit(operator_client)
        row = _wait_terminal_sql(owner, t3)
        assert row["failure_reason"] == "HUMAN_INTERVENTION_REQUIRED", row
    finally:
        mock_api.clear_fault("mfa_challenge")
    snapshot(p3)
    assert events("intervention_required") >= 1

    # ---- phase 4: lease_lost (orchestrator killed while a dispatched execute is in flight) ----------
    p4 = datetime.now(UTC)
    sp.custom(_create_script("s7b-n16-p4", "Foxtrot Logistics", "s7b-n16-p4-arm"), name="s7b-n16-p4")
    # TTL strictly above HEARTBEAT_SECONDS (10): the approve window before the kill parks a LIVE process, and a
    # sub-heartbeat TTL would let the owning beat fail t4 before the dispatched row exists (kill.when never fires).
    # The actual lapse is owned by the SIGKILL + janitor(3) path, whose speed the value does not change.
    sp.use("s7b-n16-p4", LEASE_TTL_SECONDS="11", JANITOR_SECONDS="3")  # recreation discards instance-1 logs
    barriers.reset("s7b-n16-p4-arm")
    t4 = _submit(operator_client, "Create a new customer named Foxtrot Logistics")
    barriers.wait("s7b-n16-p4-arm")
    barriers.go("s7b-n16-p4-arm")
    a4 = _pending(operator_client, t4)
    tap.inject(f"/v1/contexts/{t4}/execute", "delay", delay_ms=20000)  # the click stays in flight
    assert _decide(operator_client, a4, "approve").status_code == 200
    kill.when(
        lambda sql, params: owner(sql, params),
        "SELECT 1 FROM task_steps WHERE task_id = %s AND action_type = 'click' AND state = 'dispatched'"
        " ORDER BY seq DESC LIMIT 1",
        "orchestrator",
        params=[t4],
    )
    tap.clear_rules()
    kill.start("orchestrator")
    kill.wait_running("orchestrator")
    try:
        row = _wait_terminal_sql(owner, t4)
        assert row["failure_reason"] == "WORKER_INTERRUPTED", row
        assert row["needs_operator_review"] is True, row
    finally:
        snapshot(p4)
    assert events("lease_lost") >= 1

    # ---- phase 5: outcome_unknown (TCP reset on the sensitive execute) ------------------------------
    p5 = datetime.now(UTC)
    sp.custom(_create_script("s7b-n16-p5", "Golf Interiors", "s7b-n16-p5-arm"), name="s7b-n16-p5")
    sp.use("s7b-n16-p5")
    barriers.reset("s7b-n16-p5-arm")
    t5 = _submit(operator_client, "Create a new customer named Golf Interiors")
    barriers.wait("s7b-n16-p5-arm")
    barriers.go("s7b-n16-p5-arm")
    a5 = _pending(operator_client, t5)
    tap.inject(f"/v1/contexts/{t5}/execute", "reset")  # the execute's fate becomes unknowable
    assert _decide(operator_client, a5, "approve").status_code == 200
    try:
        row = _wait_terminal_sql(owner, t5)
        assert row["failure_reason"] == "WORKER_INTERRUPTED", row
        assert row["needs_operator_review"] is True, row
    finally:
        tap.clear_rules()
        snapshot(p5)
    assert events("outcome_unknown") >= 1

    # ---- phase 6: verification_overdue (verifier dead for the whole VERIFYING wait) -----------------
    p6 = datetime.now(UTC)
    sp.custom(_create_script("s7b-n16-p6", "Hotel Mercantile", None), name="s7b-n16-p6")
    sp.use("s7b-n16-p6", VERIFY_OVERDUE_SECONDS="3", JANITOR_SECONDS="2")
    kill.stop("verifier")
    try:
        t6 = _submit(operator_client, "Create a new customer named Hotel Mercantile")
        assert _decide(operator_client, _pending(operator_client, t6), "approve").status_code == 200
        deadline = time.monotonic() + 40
        n_over = 0
        while time.monotonic() < deadline and (n_over := events("verification_overdue")) == 0:
            snapshot(p6)
            time.sleep(1.0)
        assert n_over >= 1, "the janitor's overdue marking never reached the log"
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")
    assert _run_to_terminal(operator_client, t6)["status"] == "SUCCEEDED"
    snapshot(p6)

    # ---- phase 7: retention_run_failed (the purge's own audit insert is blocked) ---------------------
    p7 = datetime.now(UTC)
    n_purged0 = int(owner("SELECT count(*) AS n FROM audit_events WHERE event_type = 'snapshot.purged'")[0]["n"])
    _install_block(owner, "bp_n16_a7", "NEW.event_type = 'snapshot.purged'")
    try:
        seam = (
            "import asyncio, os\n"
            "from datetime import UTC, datetime, timedelta\n"
            "from browserpilot.db.engine import make_engine\n"
            "from browserpilot.observability.redaction import configure_logging, install_json_logging\n"
            "from browserpilot.orchestrator.recovery import retention_tick\n"
            "configure_logging()\n"
            # recovery.py logs through stdlib logging: the alert only reaches JSON stdout through the
            # same stdlib bridge the orchestrator main installs (main.py install_json_logging) -- mirror it
            "install_json_logging()\n"
            "async def main() -> None:\n"
            " eng = make_engine(os.environ['BP_ORCH_DATABASE_URL'])\n"
            " try:\n"
            # tomorrow's boundary: today's 03:00 run already recorded its (empty) purge at startup
            "  await retention_tick(eng, retention_days=30, now=datetime.now(UTC) + timedelta(days=1))\n"
            " except Exception:\n"
            "  pass\n"
            "asyncio.run(main())\n"
        )
        proc = stack.run("exec", "-T", "orchestrator", "python", "-I", "-c", seam, check=False)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert any(str(j.get("event")) == "retention_run_failed" for j in (json.loads(x) for x in lines)), (
            f"the blocked purge never logged its alert: {proc.stdout[-500:]} {proc.stderr[-300:]}"
        )
        n_after = int(owner("SELECT count(*) AS n FROM audit_events WHERE event_type = 'snapshot.purged'")[0]["n"])
        assert n_after == n_purged0, "a failed retention run must keep the data AND audit nothing"
    finally:
        _drop_block(owner, "bp_n16_a7")
    snapshot(p7)

    # ---- the claims that span every phase -------------------------------------------------------------
    secrets = [stack.env["MOCK_APP_WORKER_PASSWORD"], stack.env["MOCK_APP_WORKER_USERNAME"]] + [
        c.value for c in canaries if len(c.value) >= 8
    ]
    leaked = [(s, line) for s in secrets for txt in captured.values() for line in txt if s in line]
    assert not leaked, f"secret material reached a log line: {leaked[:1]}"
    for s in services:
        for line in captured[s]:
            assert isinstance(json.loads(line), dict), f"{s}: non-object log line"


# --------------------------------------------------------------------------------------------- TC-N.17


@pytest.mark.tc("TC-N.17")
def test_metrics_fields_match_values_derived_from_the_rows(
    operator_client: httpx.Client, sqlx, sp, mock_api
) -> None:
    """Four terminal shapes -- SUCCEEDED, APPROVAL_REJECTED, CANCELLED, LOGIN_FAILED -- and in each one the
    tasks.metrics mirror, the API metrics and the SQL-derived values agree field by field."""
    owner = sqlx("owner")

    def one(sql: str, task_id: str) -> dict[str, Any]:
        return owner(sql, [task_id])[0]

    keys = (
        "step_count", "duration_seconds", "approval_wait_seconds", "model_calls", "input_tokens",
        "output_tokens", "validation_rejections", "approvals_requested", "approvals_granted",
        "approvals_rejected", "verification_result", "relogin_used",
    )

    def check(task_id: str, *, expect_verified: bool) -> None:
        # The mirror lands at the terminal transition itself (finish/fail paths) or the moment the agent
        # loop leaves a parked approval that ended otherwise (reject/expire/cancel) -- within a poll
        # cycle of the decision. Its duration_seconds, though, predates finished_at for SUCCEEDED (the
        # last write happens at the VERIFYING transition) and for tasks the loop never finished, and the
        # documented convergence path is the janitor's terminal sweep (recovery.py ->
        # orch_terminal_metrics_stale, JANITOR_SECONDS=30 default). Wait through one sweep: a mirror that
        # never lands or never re-stamps is the product bug, not a slow pass.
        deadline = time.monotonic() + 45.0
        while True:
            row = one(
                "SELECT metrics AS m, relogin_used, started_at, finished_at FROM tasks WHERE id = %s", task_id
            )
            m = row["m"]
            dur = one(
                "SELECT EXTRACT(EPOCH FROM (COALESCE(finished_at, now()) - started_at)) AS d FROM tasks WHERE id = %s",
                task_id,
            )["d"]
            if all(k in m for k in keys) and abs(float(m["duration_seconds"]) - float(dur)) <= 1.0:
                break
            assert time.monotonic() < deadline, (
                f"metrics mirror never landed/converged for {task_id}: {m} vs dur {dur}"
            )
            time.sleep(0.5)
        detail = _get(operator_client, task_id)
        assert detail["metrics"] == m, "the API metrics and the tasks.metrics mirror diverged"
        for k in keys:
            assert k in m, f"metrics lacks {k}"

        assert m["step_count"] == int(one("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", task_id)["n"])
        assert m["model_calls"] == int(one("SELECT count(*) AS n FROM model_calls WHERE task_id = %s", task_id)["n"])
        assert m["validation_rejections"] == int(
            one(
                "SELECT count(*) AS n FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
                task_id,
            )["n"]
        )
        assert m["approvals_requested"] == int(one("SELECT count(*) AS n FROM approvals WHERE task_id = %s", task_id)["n"])
        for status, key in (("approved", "approvals_granted"), ("rejected", "approvals_rejected")):
            n = owner(
                "SELECT count(*) AS n FROM approvals WHERE task_id = %s AND status = %s", [task_id, status]
            )[0]["n"]
            assert m[key] == int(n), key
        aw = one(
            "SELECT COALESCE(SUM(EXTRACT(EPOCH FROM (decided_at - requested_at))), 0) AS w,"
            " count(decided_at) AS n FROM approvals WHERE task_id = %s AND decided_at IS NOT NULL",
            task_id,
        )
        # the column is integer seconds; the mirror is fractional and per-decision rounding can differ by <= 1 s
        assert abs(float(m["approval_wait_seconds"]) - float(aw["w"])) <= float(aw["n"]) + 1.0, (m, aw)
        dur = one(
            "SELECT EXTRACT(EPOCH FROM (COALESCE(finished_at, now()) - started_at)) AS d FROM tasks WHERE id = %s",
            task_id,
        )["d"]
        assert abs(float(m["duration_seconds"]) - float(dur)) <= 1.0, (m["duration_seconds"], dur)
        assert isinstance(m["relogin_used"], bool) and m["relogin_used"] == row["relogin_used"]
        for tok in ("input_tokens", "output_tokens"):
            s = one(
                "SELECT COALESCE(SUM(COALESCE((usage->>'" + tok + "')::int, 0)), 0) AS n FROM model_calls"
                " WHERE task_id = %s",
                task_id,
            )["n"]
            assert int(m[tok]) == int(s), tok
        vr = owner(
            "SELECT overall FROM verification_reports WHERE task_id = %s ORDER BY completed_at DESC LIMIT 1",
            [task_id],
        )
        expected = vr[0]["overall"] if vr else None
        assert m["verification_result"] == expected, (m["verification_result"], expected)
        if expect_verified:
            assert expected == "pass", task_id
        if m["step_count"] >= 6:
            assert m["approvals_requested"] >= 1, "a run with a sensitive step must account its approvals"

    # (a) SUCCEEDED full chain
    sp.use("NEW")
    t_succ = _submit(operator_client)
    assert _run_to_terminal(operator_client, t_succ)["status"] == "SUCCEEDED"
    check(t_succ, expect_verified=True)

    # (b) APPROVAL_REJECTED
    t_rej = _submit(operator_client)
    assert _decide(operator_client, _pending(operator_client, t_rej), "reject").status_code == 200
    t = _run_to_terminal(operator_client, t_rej)
    assert t["failure_reason"] == "APPROVAL_REJECTED", t
    check(t_rej, expect_verified=False)

    # (c) CANCELLED at AWAITING_APPROVAL
    t_can = _submit(operator_client)
    _pending(operator_client, t_can)
    assert operator_client.post(
        f"/api/tasks/{t_can}/cancel", json={}, headers=_csrf(operator_client)
    ).status_code == 200
    assert _run_to_terminal(operator_client, t_can)["status"] == "CANCELLED"
    check(t_can, expect_verified=False)

    # (d) LOGIN_FAILED
    assert mock_api.set_fault("login_reject").status_code == 200
    try:
        t_login = _submit(operator_client)
        row = _wait_terminal_sql(owner, t_login)
        assert row["failure_reason"] == "LOGIN_FAILED", row
        check(t_login, expect_verified=False)
    finally:
        mock_api.clear_fault("login_reject")


# --------------------------------------------------------------------------------------------- TC-N.21


@pytest.mark.tc("TC-N.21")
def test_timestamps_are_utc_and_expiry_math_survives_a_dst_folding_host_tz(
    operator_client: httpx.Client, sqlx, sp, clock
) -> None:
    """Host TZ = America/New_York with an approval aged across the 2026-11-01 fold: every API timestamp still
    answers as RFC 3339 UTC, and approval expiry -- pure absolute timestamptz arithmetic -- fires exactly when
    its instant passes, regardless of the wall-clock fold."""
    owner = sqlx("owner")
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()
    try:
        sp.use("NEW", SWEEPER_SECONDS="2")
        task_id = _submit(operator_client)
        assert _run_to_terminal(operator_client, task_id)["status"] == "SUCCEEDED"
        blob = json.dumps(_get(operator_client, task_id)) + json.dumps(
            operator_client.get("/api/approvals", params={"task_id": task_id}).json()
        )
        stamps = re.findall(r'"(\w*(?:created_at|started_at|finished_at|decided_at|expires_at|requested_at))": ?"([^"]+)"', blob)
        assert stamps, "no timestamps in the detail at all -- the probe is blind"
        for key, value in stamps:
            assert TS_RE.match(value), (key, value)
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            assert parsed.utcoffset() == timedelta(0), (key, value)
        for r in operator_client.get("/api/audit/export", params={"task_id": task_id}).json():
            assert TS_RE.match(str(r["created_at"])), r["created_at"]

        # a fresh approval aged ACROSS the DST fold must still expire on its absolute instant
        fold = datetime(2026, 11, 1, 6, 0, 0, tzinfo=UTC)  # 01:00 EDT == 02:00 EST -- the repeated wall hour
        t2 = _submit(operator_client)
        appr = _pending(operator_client, t2)
        secs = (datetime.now(UTC) - fold).total_seconds()
        assert secs > 0, "the fold must be in the past for the aging to land on it"
        assert clock.shift_approval(appr["id"], secs) == 1
        req = owner("SELECT requested_at, expires_at FROM approvals WHERE id = %s", [appr["id"]])[0]
        # the stack runner serialises timestamptz through the exec boundary as ISO text -- parse, don't assume
        def _asdt(v: Any) -> datetime:
            return v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))

        assert abs((_asdt(req["requested_at"]).astimezone(UTC) - fold).total_seconds()) <= 1.0, req
        assert _asdt(req["expires_at"]).astimezone(UTC) < datetime.now(UTC), "the expiry instant has passed"
        row = _wait_terminal_sql(owner, t2)
        assert row["status"] == "FAILED" and row["failure_reason"] == "APPROVAL_EXPIRED", row
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()
