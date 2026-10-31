# ruff: noqa: E501
"""Repository SQL layer: scheduler, intake, dispatch fencing, retention, housekeeping, CLI verification, NOTIFY payloads.

Members of: TC-D.17 (no SKIP LOCKED on the scheduler head), TC-D.18 (intake lease), TC-D.19 (dispatch fence vs cancel),
TC-D.21 (retention purge + audit commit in one transaction), TC-D.23 (session/throttle housekeeping role boundary),
TC-13.8 (bp-admin verify-audit-chain reports the first bad seq), plus the untagged NOTIFY half of TC-D.16
(the consumer side lives with the orchestrator in S7b; the triggers and payload shape are asserted here).

Time shifts use direct owner SQL through SQLX (plan S2 deviation note), never S4's CLK fixture.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
import uuid

import pytest
import sqlalchemy as sa
from browserpilot.admin import cli
from browserpilot.db import queue
from browserpilot.db.repos import sessions as sessions_repo
from sqlalchemy.exc import DBAPIError

from tests.fixtures.plugins.db_roles import DB, PW, SCOPE_CUSTOMER, Scenario, Sqlx, _connect

pytestmark = pytest.mark.db

HEX64 = "a" * 64
SYSTEM_CHAIN = "00000000-0000-0000-0000-000000000001"


def _url(role: str, port: int) -> str:
    return f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{port}/{DB}"


def _code(exc: BaseException) -> str | None:
    if isinstance(exc, DBAPIError):
        return getattr(exc.orig, "sqlstate", None) or getattr(exc.orig.__cause__, "sqlstate", None)
    return getattr(exc, "sqlstate", None)


# ------------------------------------------------------------------ TC-D.17 scheduler


@pytest.mark.tc("TC-D.17")
def test_scheduler_head_lock_is_not_overtaken(scn: Scenario, SQLX: Sqlx, bp_pg: int):
    """A locked head is NOT skipped: the claim reports "not now" and no later task advances (FR-46)."""
    head = scn.task()
    head.set_params()
    later = scn.task(state="RUNNING")  # its own profile; the lock scenario is about the head row

    async def go() -> bool:
        c = await _connect(bp_pg, "bp_orch")
        tr = c.transaction()
        await tr.start()
        try:
            await c.execute("SELECT id FROM tasks WHERE id = $1 FOR UPDATE", head.id)
            eng = SQLX.engine("bp_orch")
            async with eng.connect() as conn, conn.begin():
                return await queue.claim_head(conn, head.id, "orch-2")
        finally:
            await tr.rollback()
            await c.close()

    got = SQLX.arun(go())
    assert got is False
    assert head.status == "PENDING" and later.status == "RUNNING"
    # and once the lock is gone the same claim succeeds - the refusal was "not now", not "never"
    assert SQLX.with_conn("bp_orch", lambda c: queue.claim_head(c, head.id, "orch-2")) is True
    assert head.status == "RUNNING"

    # params not ready also means "not now"
    no_params = scn.task()
    assert SQLX.with_conn("bp_orch", lambda c: queue.claim_head(c, no_params.id, "orch-3")) is False
    assert no_params.status == "PENDING"
    # a second active task of the same profile: unique violation means "not now"
    busy = scn.task(state="RUNNING")
    second = scn.task()
    second.set_params()
    SQLX.run("bp_owner", "UPDATE tasks SET target_profile = $2 WHERE id = $1", second.id, busy.profile)
    assert SQLX.with_conn("bp_orch", lambda c: queue.claim_head(c, second.id, "orch-4")) is False
    assert second.status == "PENDING" and busy.status == "RUNNING"
    # no SKIP LOCKED anywhere in the scheduler SQL (skipping would let a later task overtake)
    src = inspect.getsource(queue.claim_head) + inspect.getsource(queue.fifo_head)
    assert "SKIP LOCKED" not in src


# ------------------------------------------------------------------ TC-D.18 intake lease


@pytest.mark.tc("TC-D.18")
def test_intake_claim_attempts_and_fencing(scn: Scenario, SQLX: Sqlx):
    def claim(instance: str) -> uuid.UUID | None:
        return SQLX.with_conn("bp_orch", lambda c: queue.claim_intake(c, instance))

    t = scn.task()
    assert claim("int-1") == t.id
    assert SQLX.val("bp_orch", "SELECT intake_attempts FROM tasks WHERE id = $1", t.id) == 1
    # a live lease is not reclaimable by another instance
    assert claim("int-2") is None
    # an expired lease is reclaimable; the attempt counter keeps going up
    SQLX.shift("tasks", "intake_lease_expires_at", "id = $1", 600, t.id)
    assert claim("int-2") == t.id
    SQLX.shift("tasks", "intake_lease_expires_at", "id = $1", 600, t.id)
    assert claim("int-1") == t.id  # 3rd attempt
    SQLX.shift("tasks", "intake_lease_expires_at", "id = $1", 600, t.id)
    assert claim("int-1") is None  # the 3-attempt maximum holds (FR-43)
    assert SQLX.val("bp_orch", "SELECT intake_attempts FROM tasks WHERE id = $1", t.id) == 3

    # fenced write: after a re-claim the stale owner's write fails, the current owner's succeeds
    t2 = scn.task()
    assert claim("int-a") == t2.id and t2.status == "PENDING"
    SQLX.shift("tasks", "intake_lease_expires_at", "id = $1", 600, t2.id)
    assert claim("int-b") == t2.id
    stale = SQLX.with_conn("bp_orch", lambda c: queue.write_params_fenced(c, t2.id, "int-a", SCOPE_CUSTOMER, "1"))
    assert stale is False
    ok = SQLX.with_conn("bp_orch", lambda c: queue.write_params_fenced(c, t2.id, "int-b", SCOPE_CUSTOMER, "1"))
    assert ok is True
    assert SQLX.val("bp_orch", "SELECT intake_lease_owner FROM tasks WHERE id = $1", t2.id) is None
    assert SQLX.val("bp_orch", "SELECT params IS NOT NULL FROM tasks WHERE id = $1", t2.id) is True

    # malformed release: fenced by attempt number, and it frees the lease without waiting for expiry
    t3 = scn.task()
    assert claim("int-c") == t3.id
    att = SQLX.val("bp_orch", "SELECT intake_attempts FROM tasks WHERE id = $1", t3.id)
    wrong = SQLX.with_conn("bp_orch", lambda c: queue.release_intake_malformed(c, t3.id, "int-c", att + 1))
    assert wrong is False
    rel = SQLX.with_conn("bp_orch", lambda c: queue.release_intake_malformed(c, t3.id, "int-c", att))
    assert rel is True
    assert SQLX.val("bp_orch", "SELECT intake_last_error FROM tasks WHERE id = $1", t3.id) == "malformed"
    # the next claim succeeds immediately (no lease wait) - attempt 2; the provider-error attempt is still live
    assert claim("int-d") == t3.id
    assert SQLX.with_conn("bp_orch", lambda c: queue.record_intake_provider_error(c, t3.id, "int-d", att + 1)) is True
    # a task that is param'd or exhausted is never re-claimed for intake; t3 is only parked on its live lease
    assert claim("int-e") is None
    assert SQLX.val(
        "bp_orch",
        "SELECT count(*) FROM tasks WHERE params IS NULL AND intake_attempts < 3 "
        "AND (intake_lease_expires_at IS NULL OR intake_lease_expires_at < now())",
    ) == 0
    # after the lease lapses, t3's third and final attempt is claimable
    SQLX.shift("tasks", "intake_lease_expires_at", "id = $1", 600, t3.id)
    assert claim("int-f") == t3.id
    assert claim("int-g") is None


# ------------------------------------------------------------------ TC-D.19 dispatch fence


@pytest.mark.tc("TC-D.19")
def test_dispatch_fence_predicates(scn: Scenario, SQLX: Sqlx):
    def fence(task_id: uuid.UUID, instance: str) -> bool:
        return SQLX.with_conn("bp_orch", lambda c: queue.fence_dispatch(c, task_id, instance))

    t = scn.task(state="RUNNING")  # fixture lease: lease_owner 'orch-1', live 5 minutes
    assert fence(t.id, "orch-1") is True
    assert fence(t.id, "intruder") is False  # lease owner predicate false
    SQLX.shift("tasks", "lease_expires_at", "id = $1", 3600, t.id)
    assert fence(t.id, "orch-1") is False  # expired lease predicate false
    done = scn.task(state="SUCCEEDED")
    assert fence(done.id, "orch-1") is False  # status predicate false
    assert fence(scn.task().id, "orch-1") is False  # still PENDING


@pytest.mark.tc("TC-D.19")
def test_dispatch_and_cancel_serialise_on_the_task_row(scn: Scenario, SQLX: Sqlx):
    t = scn.task(state="RUNNING")
    later = scn.task(state="RUNNING")

    async def race(task_id: uuid.UUID, commit: bool) -> tuple[str | None, bool]:
        api = SQLX.engine("bp_api")
        orch = SQLX.engine("bp_orch")
        async with api.connect() as c1:
            tr1 = await c1.begin()
            await c1.execute(
                sa.text("UPDATE tasks SET status = 'CANCELLED' WHERE id = :t AND status = 'RUNNING'"),
                {"t": task_id},
            )
            # the API cancel now holds the tasks row lock; the orchestrator's fence UPDATE targets the
            # same row and must block on it, never read past it (shared lock order: tasks row first)
            blocked = None
            async with orch.connect() as c2:
                try:
                    async with c2.begin():
                        await c2.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
                        await queue.fence_dispatch(c2, task_id, "orch-1")
                except DBAPIError as exc:
                    blocked = _code(exc)
            if commit:
                await tr1.commit()
            else:
                await tr1.rollback()
        # after the lock is released the fence re-runs against the visible state
        async with orch.connect() as c3:
            async with c3.begin():
                won = await queue.fence_dispatch(c3, task_id, "orch-1")
        return blocked, won

    blocked, won = SQLX.arun(race(t.id, commit=True))
    assert blocked == "55P03" and won is False  # cancel wins; the dispatch transaction sees CANCELLED
    assert t.status == "CANCELLED"
    blocked, won = SQLX.arun(race(later.id, commit=False))
    assert blocked == "55P03" and won is True  # cancel rolled back; the dispatch transaction wins
    assert later.status == "RUNNING"


# ------------------------------------------------------------------ TC-D.21 retention


@pytest.mark.tc("TC-D.21")
def test_retention_purge_and_audit_commit_together(scn: Scenario, SQLX: Sqlx, bp_pg: int):
    from browserpilot.db.repos import snapshots

    old = scn.task(state="RUNNING")
    step = old.add_step()
    sid = SQLX.one(
        "bp_orch",
        "INSERT INTO snapshots (task_id, snapshot_seq, page_path, content, content_sha256, element_count)"
        " VALUES ($1, 1, '/app/c/new', '{\"a\":1}'::jsonb, $2, 3) RETURNING id",
        old.id,
        HEX64,
    )["id"]
    SQLX.run("bp_orch", "UPDATE task_steps SET snapshot_id = $2, snapshot_sha256 = $3 WHERE id = $1", step, sid, HEX64)
    SQLX.shift("snapshots", "expires_at", "id = $1", 31 * 86400, sid)
    fresh = scn.task(state="RUNNING")
    fresh_id = SQLX.one(
        "bp_orch",
        "INSERT INTO snapshots (task_id, snapshot_seq, page_path, content, content_sha256, element_count)"
        " VALUES ($1, 1, '/app/c/x', '{\"b\":2}'::jsonb, $2, 1) RETURNING id",
        fresh.id,
        "b" * 64,
    )["id"]
    # an old model call with payloads, and a fresh one
    mc = SQLX.one(
        "bp_orch",
        "INSERT INTO model_calls (task_id, step_id, outcome, purpose, provider, model, prompt_template_version,"
        " temperature, attempts, request_sha256, request_redacted, response_redacted)"
        " VALUES ($1, $2, 'step', 'next_action', 'anthropic', 'm', '1', 0.05, 1, $3, '{\"q\":1}'::jsonb, '{\"r\":1}'::jsonb)"
        " RETURNING id",
        old.id,
        step,
        HEX64,
    )["id"]
    SQLX.shift("model_calls", "created_at", "id = $1", 31 * 86400, mc)
    mc2 = SQLX.one(
        "bp_orch",
        "INSERT INTO model_calls (task_id, outcome, purpose, provider, model, prompt_template_version,"
        " temperature, attempts, request_sha256, request_redacted)"
        " VALUES ($1, 'extraction', 'param_extraction', 'anthropic', 'm', '1', 0.05, 1, $2, '{\"q\":1}'::jsonb)"
        " RETURNING id",
        old.id,
        HEX64,
    )["id"]
    done = scn.task(state="SUCCEEDED")
    n_audit = SQLX.val("postgres", "SELECT count(*) FROM audit_events")
    n_reports = SQLX.val("postgres", "SELECT count(*) FROM verification_reports")
    n_tasks = SQLX.val("postgres", "SELECT count(*) FROM tasks")

    out = SQLX.with_conn("bp_orch", lambda c: snapshots.purge_expired(c, retention_days=30))
    assert out["snapshots_deleted"] == 1 and out["model_payloads_nulled"] == 1
    assert SQLX.one("bp_owner", "SELECT id FROM snapshots WHERE id = $1", sid) is None
    assert SQLX.one("bp_owner", "SELECT id FROM snapshots WHERE id = $1", fresh_id) is not None
    assert SQLX.val("bp_orch", "SELECT snapshot_id FROM task_steps WHERE id = $1", step) is None
    assert SQLX.val("bp_orch", "SELECT snapshot_sha256 FROM task_steps WHERE id = $1", step) == HEX64
    assert SQLX.val("bp_orch", "SELECT request_redacted FROM model_calls WHERE id = $1", mc) is None
    assert SQLX.val("bp_orch", "SELECT payloads_purged_at IS NOT NULL FROM model_calls WHERE id = $1", mc) is True
    assert SQLX.val("bp_orch", "SELECT request_redacted FROM model_calls WHERE id = $1", mc2) is not None
    # tasks, verification reports and the audit trail survive (FR-6: retention never touches the audit trail)
    assert SQLX.val("postgres", "SELECT count(*) FROM audit_events") == n_audit + 1
    assert SQLX.val("postgres", "SELECT count(*) FROM verification_reports") == n_reports
    assert SQLX.val("postgres", "SELECT count(*) FROM tasks") == n_tasks
    assert done.status == "SUCCEEDED"
    ev = SQLX.one(
        "postgres",
        "SELECT chain_id, payload FROM audit_events WHERE event_type = 'snapshot.purged' ORDER BY id DESC LIMIT 1",
    )
    assert str(ev["chain_id"]) == SYSTEM_CHAIN
    assert ev["payload"]["snapshots_deleted"] == 1 and ev["payload"]["model_payloads_nulled"] == 1
    assert "cutoff" in ev["payload"]
    assert SQLX.val("bp_owner", "SELECT ok FROM audit_verify_chain($1)", uuid.UUID(SYSTEM_CHAIN)) is True

    # a run with nothing to delete is still audited
    out2 = SQLX.with_conn("bp_orch", lambda c: snapshots.purge_expired(c, retention_days=30))
    assert out2["snapshots_deleted"] == 0 and out2["model_payloads_nulled"] == 0
    assert (
        SQLX.val(
            "postgres",
            "SELECT count(*) FROM audit_events WHERE event_type = 'snapshot.purged'"
            " AND payload->>'snapshots_deleted' = '0'",
        )
        == 1
    )

    # a failing audit write rolls the purge back: hold the system chain row locked so audit_append
    # times out inside the purge transaction
    target = scn.task(state="RUNNING")
    doomed = SQLX.one(
        "bp_orch",
        "INSERT INTO snapshots (task_id, snapshot_seq, page_path, content, content_sha256, element_count)"
        " VALUES ($1, 1, '/app/c/zz', '{\"a\":1}'::jsonb, $2, 1) RETURNING id",
        target.id,
        "c" * 64,
    )["id"]
    SQLX.shift("snapshots", "expires_at", "id = $1", 31 * 86400, doomed)
    n_events = SQLX.val("postgres", "SELECT count(*) FROM audit_events")

    async def poisoned() -> None:
        c = await _connect(bp_pg, "postgres")
        tr = c.transaction()
        await tr.start()
        outcome: str = "ok"
        try:
            await c.execute("SELECT chain_id FROM audit_chains WHERE chain_id = $1 FOR UPDATE", uuid.UUID(SYSTEM_CHAIN))
            eng = SQLX.engine("bp_orch")
            async with eng.connect() as conn:
                trans = await conn.begin()
                try:
                    await conn.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
                    await snapshots.purge_expired(conn, retention_days=30)
                except DBAPIError as exc:
                    outcome = _code(exc) or "unknown"
                finally:
                    await trans.rollback()
        finally:
            await tr.rollback()
            await c.close()
        assert outcome == "55P03", outcome

    SQLX.arun(poisoned())
    assert SQLX.one("bp_owner", "SELECT id FROM snapshots WHERE id = $1", doomed) is not None
    assert SQLX.val("postgres", "SELECT count(*) FROM audit_events") == n_events


# ------------------------------------------------------------------ TC-D.23 housekeeping


@pytest.mark.tc("TC-D.23")
def test_session_and_throttle_purge_role_boundary(scn: Scenario, SQLX: Sqlx):
    u = scn.user()
    live = scn.session(u)
    expired = scn.session(u)
    # absolute-expired but idle still alive; created_at moves with it so sessions_check
    # (absolute_expires_at > created_at) holds: created -9 h, absolute -2 h
    SQLX.shift("sessions", "created_at", "token_hash = $1", 3600 * 9, expired.token_hash)
    SQLX.shift("sessions", "absolute_expires_at", "token_hash = $1", 3600 * 10, expired.token_hash)
    revoked_long = scn.session(u)
    SQLX.run("bp_api", "UPDATE sessions SET revoked_at = now() - interval '8 days' WHERE token_hash = $1", revoked_long.token_hash)
    revoked_recent = scn.session(u)
    SQLX.run("bp_api", "UPDATE sessions SET revoked_at = now() - interval '1 hour' WHERE token_hash = $1", revoked_recent.token_hash)
    SQLX.run("bp_api", "INSERT INTO login_throttle (username_key, failed_count, updated_at) VALUES ('old_user', 1, now() - interval '25 hours')")
    SQLX.run("bp_api", "INSERT INTO login_throttle (username_key, failed_count) VALUES ('fresh_user', 1)")
    # a locked row is idle past 24 h by updated_at, but locked_until in the future must protect it
    SQLX.run("bp_api", "INSERT INTO login_throttle (username_key, failed_count, locked_until, updated_at) VALUES ('locked_user', 5, now() + interval '5 minutes', now() - interval '25 hours')")

    n = SQLX.with_conn("bp_api", lambda c: sessions_repo.purge_expired(c))
    assert n == 2  # the absolute-expired and the >7-day-revoked sessions only
    assert SQLX.val("bp_api", "SELECT count(*) FROM sessions WHERE token_hash = $1", live.token_hash) == 1
    assert SQLX.val("bp_api", "SELECT count(*) FROM sessions WHERE token_hash = $1", revoked_recent.token_hash) == 1
    m = SQLX.with_conn("bp_api", lambda c: sessions_repo.throttle_purge_idle(c))
    assert m == 1
    assert SQLX.val("bp_api", "SELECT count(*) FROM login_throttle WHERE username_key = 'fresh_user'") == 1
    assert SQLX.val("bp_api", "SELECT count(*) FROM login_throttle WHERE username_key = 'locked_user'") == 1

    # bp_orch has no access to either table: the same purge run as bp_orch is refused, nothing deleted
    with pytest.raises(DBAPIError):
        SQLX.with_conn("bp_orch", lambda c: sessions_repo.purge_expired(c))
    with pytest.raises(DBAPIError):
        SQLX.with_conn(
            "bp_orch",
            lambda c: c.execute(sa.text("DELETE FROM login_throttle WHERE updated_at < now() - interval '24 hours'")),
        )
    assert SQLX.sqlstate("bp_orch", "DELETE FROM login_throttle") == "42501"
    assert SQLX.sqlstate("bp_orch", "DELETE FROM sessions") == "42501"
    # the refused transactions changed nothing
    assert SQLX.val("bp_api", "SELECT count(*) FROM sessions WHERE token_hash = $1", live.token_hash) == 1
    assert SQLX.val("bp_api", "SELECT count(*) FROM login_throttle WHERE username_key = 'fresh_user'") == 1
    assert (
        SQLX.val(
            "bp_api",
            "SELECT count(*) FROM login_throttle WHERE username_key IN ('old_user','locked_user')",
        )
        == 1
    )


# ------------------------------------------------------------------ TC-13.8 verify-audit-chain CLI


def _tamper_owner(SQLX: Sqlx, sql: str, *args) -> None:
    """The offline-DBA scenario: the table owner may DISABLE TRIGGER ALL (the only remaining write path after
    the S2 hardening); verify-audit-chain must catch what such a tamper leaves behind."""
    SQLX.run("postgres", "ALTER TABLE audit_events DISABLE TRIGGER ALL")
    SQLX.run("postgres", "ALTER TABLE audit_chains DISABLE TRIGGER ALL")
    try:
        SQLX.run("postgres", sql, *args)
    finally:
        SQLX.run("postgres", "ALTER TABLE audit_events ENABLE TRIGGER ALL")
        SQLX.run("postgres", "ALTER TABLE audit_chains ENABLE TRIGGER ALL")


def _seed_task_chain(scn: Scenario, SQLX: Sqlx, n: int) -> uuid.UUID:
    t = scn.task()
    for i in range(n):
        SQLX.run(
            "bp_orch",
            "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer',"
            " jsonb_build_object('count', $2::int), NULL)",
            t.id,
            i,
        )
    return t.id


@pytest.mark.tc("TC-13.8")
def test_verify_audit_chain_cli_reports_first_bad_seq(scn: Scenario, SQLX: Sqlx, bp_pg: int, capsys, monkeypatch):
    monkeypatch.setenv("BP_MIGRATE_DATABASE_URL", _url("bp_owner", bp_pg))
    broken = _seed_task_chain(scn, SQLX, 3)
    intact = _seed_task_chain(scn, SQLX, 2)
    assert cli.main(["verify-audit-chain"]) == 0
    assert SQLX.val("postgres", "SELECT ok FROM audit_verify_chain($1)", intact) is True

    # (a) edited payload byte mid-chain -> first bad seq = that row
    _tamper_owner(SQLX, "UPDATE audit_events SET payload = '{\"count\":99}'::jsonb WHERE chain_id = $1 AND seq = 2", broken)
    assert cli.main(["verify-audit-chain"]) == 1
    assert "BROKEN at seq 2" in capsys.readouterr().out
    # an intact chain still verifies and is not blamed
    assert SQLX.val("postgres", "SELECT ok FROM audit_verify_chain($1)", intact) is True

    # (b) deleted row -> gap: the first row after the gap reports its own seq
    _tamper_owner(SQLX, "DELETE FROM audit_events WHERE chain_id = $1 AND seq = 1", broken)
    assert cli.main(["verify-audit-chain"]) == 1
    assert "BROKEN at seq 2" in capsys.readouterr().out

    # (c) reordered seq -> mismatch at the swap point
    _tamper_owner(SQLX, "UPDATE audit_events SET seq = seq * 10 WHERE chain_id = $1 AND seq = 3", broken)
    assert cli.main(["verify-audit-chain"]) == 1

    # (d) truncated tail -> detected through audit_chains.last_hash, reported one past the end
    _seed_task_chain(scn, SQLX, 2)  # keep the chain count away from the just-blamed one
    other = _seed_task_chain(scn, SQLX, 2)
    _tamper_owner(SQLX, "DELETE FROM audit_events WHERE chain_id = $1 AND seq = 2", other)
    assert cli.main(["verify-audit-chain"]) == 1
    assert "BROKEN at seq 2" in capsys.readouterr().out


# ------------------------------------------------------------------ untagged NOTIFY payloads (TC-D.16 consumer side: S7b)


def test_notify_carries_the_task_id_only(scn: Scenario, SQLX: Sqlx, bp_pg: int):
    seen: list[tuple[str, str]] = []
    ready = threading.Event()
    stop = threading.Event()

    def listen() -> None:
        async def _g() -> None:
            c = await _connect(bp_pg, "postgres")

            def cb(_conn, _pid, channel, payload):  # asyncpg listener callback, fired on this loop
                seen.append((channel, payload))

            for ch in ("task_pending", "task_verifying", "task_terminal", "approval_decided"):
                await c.add_listener(ch, cb)
            await c.execute("SELECT 1")  # round trip forces LISTEN delivery before readiness is signalled
            ready.set()
            while not stop.is_set():
                await asyncio.sleep(0.05)
            await c.close()

        asyncio.run(_g())

    th = threading.Thread(target=listen, daemon=True)
    th.start()
    assert ready.wait(10)

    t = scn.task()  # INSERT -> task_pending
    t.set_params()  # params NULL -> value -> task_pending
    t.to_running()
    t.to_awaiting()
    t.decide("reject")
    t2 = scn.task(state="RUNNING")
    t2.to_verifying()
    t2.to_succeeded()  # task_terminal
    time.sleep(0.5)
    stop.set()
    th.join(timeout=5)

    # every notification payload is the bare task id: never the decision, never a payload
    assert seen
    assert all(p in (str(t.id), str(t2.id)) for _, p in seen), seen
    assert ("task_pending", str(t.id)) in seen
    assert ("approval_decided", str(t.id)) in seen
    assert ("task_verifying", str(t2.id)) in seen
    assert ("task_terminal", str(t2.id)) in seen
    assert not any("approve" in p or "reject" in p or "," in p for _, p in seen)
