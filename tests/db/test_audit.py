# ruff: noqa: E501
"""audit_events / audit_chains: append-only layers, gap-free chain, allowlist, heartbeats.

TC-13.6, TC-25.12   no UPDATE/DELETE/TRUNCATE (nor INSERT for anyone but audit_write) on the audit tables
TC-13.7, TC-D.15    audit_append computes gap-free seq and the chain hash
TC-13.9             8 concurrent writers x 100 events
TC-13.14            Python recomputation equals the SQL function and the stored hash
TC-D.24             the audit_append allowlist (DB 3.9a)
TC-D.28, TC-26.7    service_heartbeats / orchestrator_status
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from browserpilot.db import audit as audit_mod
from browserpilot.db.models import SYSTEM_CHAIN_ID

from tests.db import audit_matrix as am
from tests.fixtures.plugins.db_roles import _LOOP, _connect

pytestmark = pytest.mark.db


def _seed_events(scn, x, n=3):
    t = scn.task(state="RUNNING")
    for i in range(n):
        x.run("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', $2::jsonb, NULL)", t.id, {"count": i})
    return t


@pytest.mark.tc("TC-13.6")
def test_app_roles_cannot_modify_or_truncate_audit_tables(scn, SQLX):
    x = SQLX
    _seed_events(scn, x)
    for role in ("bp_api", "bp_orch"):
        for table in ("audit_events", "audit_chains"):
            for sql in (f"UPDATE {table} SET chain_id = chain_id", f"DELETE FROM {table}", f"TRUNCATE {table}"):
                assert x.sqlstate(role, sql) == "42501", (role, sql)
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events") >= 3


@pytest.mark.tc("TC-25.12")
def test_owner_and_every_role_denied_on_audit_tables(scn, SQLX):
    x = SQLX
    t = _seed_events(scn, x)
    row = x.one("bp_owner", "SELECT * FROM audit_events WHERE task_id = $1 ORDER BY seq LIMIT 1", t.id)
    ins_event = ("INSERT INTO audit_events (chain_id, task_id, seq, actor, event_type, payload, prev_hash, hash, created_at) "
                 "VALUES ($1, $1, 99, 'system', 'task.created', '{}'::jsonb, decode(repeat('00', 32), 'hex'), decode(repeat('11', 32), 'hex'), now())")
    ins_chain = "INSERT INTO audit_chains VALUES (gen_random_uuid(), 0, decode(repeat('00', 32), 'hex'))"
    for role in ("bp_api", "bp_orch", "bp_verifier", "bp_owner"):
        for sql, args in (
            (ins_event, (t.id,)),
            (ins_chain, ()),
            ("UPDATE audit_events SET payload = '{}'::jsonb", ()),
            ("DELETE FROM audit_events", ()),
            ("TRUNCATE audit_events", ()),
            ("UPDATE audit_chains SET last_seq = last_seq + 1", ()),
            ("UPDATE audit_chains SET last_hash = decode(repeat('22', 32), 'hex')", ()),
            ("DELETE FROM audit_chains", ()),
            ("TRUNCATE audit_chains", ()),
        ):
            assert x.sqlstate(role, sql, *args) == "42501", (role, sql[:40])
    assert row is not None and am.chain_ok(x, t.id)
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE seq = 99") == 0


@pytest.mark.tc("TC-13.7")
def test_audit_append_is_the_only_write_path_and_is_gap_free(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    for role in ("bp_api", "bp_orch", "bp_verifier", "bp_owner"):
        assert x.sqlstate(role, "INSERT INTO audit_events (chain_id, task_id, seq, actor, event_type, payload, prev_hash, hash, created_at) "
                          "VALUES ($1, $1, 50, 'system', 'task.created', '{}'::jsonb, decode(repeat('00', 32), 'hex'), decode(repeat('11', 32), 'hex'), now())", t.id) == "42501", role
    ids = [x.val("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', $2::jsonb, NULL)", t.id, {"n": i}) for i in range(5)]
    assert ids == sorted(ids) and len(set(ids)) == 5
    seqs = [r["seq"] for r in x.run("bp_owner", "SELECT seq FROM audit_events WHERE task_id = $1 ORDER BY seq", t.id)]
    assert seqs == list(range(1, len(seqs) + 1))
    head = x.one("bp_owner", "SELECT last_seq, last_hash FROM audit_chains WHERE chain_id = $1", t.id)
    last = x.one("bp_owner", "SELECT seq, hash FROM audit_events WHERE task_id = $1 ORDER BY seq DESC LIMIT 1", t.id)
    assert head["last_seq"] == last["seq"] and bytes(head["last_hash"]) == bytes(last["hash"])
    assert am.chain_ok(x, t.id)
    # the function pins its search path
    cfg = x.val("bp_owner", "SELECT proconfig FROM pg_proc WHERE proname = 'audit_append'")
    assert "search_path=pg_catalog, pg_temp" in cfg


@pytest.mark.tc("TC-D.15")
def test_audit_append_semantics(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    # gap-free seq, hash equals the Python recomputation
    for i in range(4):
        x.run("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', $2::jsonb, NULL)", t.id, {"count": i})
    assert _python_chain_check(x, t.id).ok
    # chain_id = task_id: a task event on another chain is refused
    assert x.sqlstate("bp_orch", "SELECT audit_append($1, $2, NULL, 'system', 'system.find_customer', '{}'::jsonb, NULL)", uuid.uuid4(), t.id) == "23514"
    # a non-task event goes to the system chain (task NULL)
    x.run("bp_orch", "SELECT audit_append($1, NULL, NULL, 'system', 'system.startup_recovery', '{\"instance_id\":\"o\"}'::jsonb, NULL)", SYSTEM_CHAIN_ID)
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE chain_id = $1 AND task_id IS NULL", SYSTEM_CHAIN_ID) == 1
    assert _python_chain_check(x, SYSTEM_CHAIN_ID).ok
    # audit_user_actor: a user id requires actor 'user' (bp_api with a live session user and actor system)
    assert x.sqlstate("bp_api", "SELECT audit_append($1, NULL, NULL, 'system', 'auth.login_succeeded', '{}'::jsonb, $2)", SYSTEM_CHAIN_ID, scn.operator.id) == "23514"
    assert x.sqlstate("bp_api", "SELECT audit_append($1, NULL, NULL, 'user', 'auth.login_succeeded', '{}'::jsonb, $2)", SYSTEM_CHAIN_ID, scn.operator.id) is None
    # the payload must be an object
    assert x.sqlstate("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', '[1]'::jsonb, NULL)", t.id) == "23514"
    assert x.sqlstate("bp_orch", "SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', '\"x\"'::jsonb, NULL)", t.id) == "23514"
    # a rejected append leaves the sequence gap-free (the whole statement rolled back)
    seqs = [r["seq"] for r in x.run("bp_owner", "SELECT seq FROM audit_events WHERE chain_id = $1 ORDER BY seq", t.id)]
    assert seqs == list(range(1, len(seqs) + 1))
    assert am.chain_ok(x, t.id) and am.chain_ok(x, SYSTEM_CHAIN_ID)


@pytest.mark.tc("TC-13.9")
def test_eight_concurrent_writers_one_chain(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    port = x.port
    base = x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1", t.id)  # task.created + RUNNING

    async def writer(w: int) -> None:
        c = await _connect(port, "bp_orch")
        try:
            for i in range(100):
                await c.fetchval("SELECT audit_append($1, $1, NULL, 'system', 'system.find_customer', $2::jsonb, NULL)", t.id, {"w": w, "i": i})
        finally:
            await c.close()

    async def go():
        await asyncio.gather(*(writer(w) for w in range(8)))

    _LOOP.run_until_complete(go())
    rows = x.run("bp_owner", "SELECT seq FROM audit_events WHERE task_id = $1 ORDER BY seq", t.id)
    seqs = [r["seq"] for r in rows]
    total = base + 800
    assert len(seqs) == total and seqs == list(range(1, total + 1))
    r = x.one("bp_owner", "SELECT ok, events FROM audit_verify_chain($1)", t.id)
    assert r["ok"] and r["events"] == total
    assert _python_chain_check(x, t.id).ok


# ---------------------------------------------------------------- python recomputation (TC-13.14)

def _python_chain_check(x, chain):
    rows = x.run("bp_owner",
                 "SELECT chain_id, task_id, step_id, seq, actor::text AS actor, actor_user_id, event_type::text AS event_type, payload::text AS payload_text, "
                 "prev_hash, hash, created_at FROM audit_events WHERE chain_id = $1 ORDER BY seq", chain)
    head = x.one("bp_owner", "SELECT last_seq, last_hash FROM audit_chains WHERE chain_id = $1", chain)
    parsed = [{**dict(r), "payload": audit_mod.parse_jsonb_text(r["payload_text"])} for r in rows]
    return audit_mod.verify_chain_rows(parsed, head_hash=bytes(head["last_hash"]), head_seq=head["last_seq"])


@pytest.mark.tc("TC-13.14")
def test_python_hash_equals_sql_for_every_event(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    step = t.add_step()
    payloads = [
        {},
        {"k": 1, "kk": "v", "a": None, "b": True, "c": False},
        {"nested": {"z": [1, 2, {"y": "x"}], "aa": 1.50, "a": 100000000000000000000}},
        {"text": 'quote " back \\ slash \n newline \t tab \u0001 ctrl', "uni": "café ☃ \U0001f600"},
        {"price": 450.00, "tiny": 0.000001, "neg": -3, "big": 12345678901234567890.123456789},
        {"keys_order": {"bb": 1, "a": 2, "aaa": 3, "": 4, "B": 5, "é": 6}},
    ]
    for p in payloads:
        x.run("bp_orch", "SELECT audit_append($1, $1, $2, 'system', 'action.validated', $3::jsonb, NULL)", t.id, step, p)
    x.run("bp_api", "SELECT audit_append($1, $2, NULL, 'user', 'task.cancel_requested', $3::jsonb, $4)", t.id, t.id, {"from_status": "RUNNING"}, scn.operator.id)
    rows = x.run("bp_owner", "SELECT chain_id, task_id, step_id, seq, actor::text AS actor, actor_user_id, event_type::text AS event_type, payload::text AS pt, prev_hash, hash, created_at FROM audit_events WHERE chain_id = $1 ORDER BY seq", t.id)
    assert len(rows) >= 8  # task.created + state change + the 7 above
    prev = audit_mod.GENESIS_HASH
    for r in rows:
        py = audit_mod.chain_hash(prev, chain_id=r["chain_id"], seq=r["seq"], task_id=r["task_id"], step_id=r["step_id"], actor=r["actor"], event_type=r["event_type"],
                                  actor_user_id=r["actor_user_id"], payload=audit_mod.parse_jsonb_text(r["pt"]), created_at=r["created_at"])
        assert py == bytes(r["hash"]), (r["seq"], r["pt"])
        prev = bytes(r["hash"])
    # the SQL function agrees, and an exported copy (plain python values, no database) verifies offline
    assert am.chain_ok(x, t.id)
    export = [{"chain_id": str(r["chain_id"]), "task_id": r["task_id"], "step_id": r["step_id"], "seq": r["seq"], "actor": r["actor"],
               "actor_user_id": r["actor_user_id"], "event_type": r["event_type"], "payload": audit_mod.parse_jsonb_text(r["pt"]),
               "prev_hash": bytes(r["prev_hash"]), "hash": bytes(r["hash"]), "created_at": r["created_at"].astimezone(UTC)} for r in rows]
    assert audit_mod.verify_chain_rows(export, head_hash=prev).ok
    export[2]["payload"] = {**export[2]["payload"], "tampered": True}
    bad = audit_mod.verify_chain_rows(export, head_hash=prev)
    assert not bad.ok and bad.first_bad_seq == export[2]["seq"]
    assert audit_mod.jsonb_text({"b": Decimal("1.50"), "a": [1, None]}) == '{"a": [1, null], "b": 1.50}'
    assert datetime.now(UTC).tzinfo is not None


# ---------------------------------------------------------------- allowlist


@pytest.mark.tc("TC-D.24")
def test_audit_append_allowlist_matrix(scn, SQLX):
    problems, refused = am.run_matrix(scn, SQLX, lambda task_id: am.raw_attempt(SQLX, task_id))
    assert problems == []
    assert refused >= 50
    # approval.decided and verification.completed appear only after approval_decide / verifier_complete
    a = scn.task(state="AWAITING_APPROVAL")
    assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.decided'", a.id) == 0
    assert a.decide("approve") == "approved"
    assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.decided'", a.id) == 1
    v = scn.task(state="VERIFYING")
    assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'verification.completed'", v.id) == 0
    assert v.complete("pass")
    assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'verification.completed'", v.id) == 1
    assert am.chain_ok(SQLX, a.id) and am.chain_ok(SQLX, v.id)


@pytest.mark.tc("TC-D.28")
def test_heartbeat_and_status_checks(scn, SQLX):
    x = SQLX
    assert x.sqlstate("bp_owner", "INSERT INTO service_heartbeats (service, instance) VALUES ('orchestrator', 'o')") == "23514"
    assert x.sqlstate("bp_verifier", "INSERT INTO service_heartbeats (service, instance) VALUES ('orchestrator', 'o')") == "23514"
    assert x.sqlstate("bp_verifier", "INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'v1')") is None
    assert x.sqlstate("bp_owner", "INSERT INTO orchestrator_status (id, instance) VALUES (2, 'o')") == "23514"
    assert x.sqlstate("bp_orch", "INSERT INTO orchestrator_status (id, instance, problems) VALUES (1, 'o', '{\"a\":1}'::jsonb)") == "23514"
    assert x.sqlstate("bp_orch", "INSERT INTO orchestrator_status (id, instance, problems) VALUES (1, 'o', '[]'::jsonb)") is None
    assert x.sqlstate("bp_orch", "INSERT INTO orchestrator_status (id, instance) VALUES (1, 'o2')") == "23505"  # single row
    assert x.sqlstate("bp_orch", "UPDATE orchestrator_status SET problems = '\"x\"'::jsonb WHERE id = 1") == "23514"


@pytest.mark.tc("TC-26.7")
def test_nobody_but_the_verifier_can_beat_for_it(scn, SQLX):
    x = SQLX
    for role in ("bp_api", "bp_orch"):
        for sql in ("INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'forged') ON CONFLICT (service) DO UPDATE SET beat_at = now()",
                    "UPDATE service_heartbeats SET beat_at = now()", "DELETE FROM service_heartbeats"):
            assert x.sqlstate(role, sql) == "42501", (role, sql[:30])
    for sql in ("INSERT INTO orchestrator_status (id, instance) VALUES (1, 'forged')", "UPDATE orchestrator_status SET worker_ok = true"):
        assert x.sqlstate("bp_verifier", sql) == "42501"
        assert x.sqlstate("bp_api", sql) == "42501"
    # positive controls: each writes its own row
    assert x.sqlstate("bp_verifier", "INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'v1') ON CONFLICT (service) DO UPDATE SET beat_at = now(), instance = EXCLUDED.instance") is None
    assert x.sqlstate("bp_orch", "INSERT INTO orchestrator_status (id, instance) VALUES (1, 'o1') ON CONFLICT (id) DO UPDATE SET beat_at = now()") is None
    # the orchestrator cannot make /ready green while the verifier is dead: it cannot touch the verifier row
    x.shift("service_heartbeats", "beat_at", "service = 'verifier'", 3600)
    age = x.val("bp_api", "SELECT extract(epoch FROM now() - beat_at) FROM service_heartbeats WHERE service = 'verifier'")
    assert age >= 3600
    assert x.sqlstate("bp_orch", "UPDATE service_heartbeats SET beat_at = now()") == "42501"
