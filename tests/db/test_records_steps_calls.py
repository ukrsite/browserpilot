# ruff: noqa: E501
"""task_records, task_steps and model_calls constraints.

TC-7.13, TC-25.11   verification inputs frozen
TC-25.10            task_records is insert-only, with three uniqueness rules
TC-13.13, TC-25.8, TC-D.20   composite FK and the model_calls outcome CHECK matrix
TC-D.29             steps_invalid_iff_state, UNIQUE (task_id, seq), (task_id, id), state transitions hit intended rows
"""

from __future__ import annotations

import itertools
import uuid

import pytest

pytestmark = pytest.mark.db

REC = "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) VALUES ($1, $2, $3, $4, now())"
ARTIFACT = '[{"kind":"customer","id":"1"}]'


def _frozen_cases(scn, x):
    """Tasks whose verification inputs are frozen: verifying, and VERIFYING -> CANCELLED, and with a report."""
    a = scn.task(state="RUNNING")
    a.to_verifying()
    b = scn.task(state="RUNNING")
    b.to_verifying()
    b.to_cancelled()
    c = scn.task(state="VERIFYING")
    assert c.complete("pass")
    return {"verifying": a, "verifying_cancelled": b, "succeeded": c}


@pytest.mark.tc("TC-7.13")
def test_verification_inputs_are_frozen(scn, SQLX):
    x = SQLX
    for name, t in _frozen_cases(scn, x).items():
        assert t.row()["verifying_started_at"] is not None, name
        assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = $2::jsonb WHERE id = $1", t.id, ARTIFACT) == "23514", name
        step = t.add_step()  # steps may still be appended by bp_orch; only the records are frozen
        assert x.sqlstate("bp_orch", REC, t.id, step, "customer", str(100 + len(name))) == "23514", name
    assert x.val("bp_owner", "SELECT count(*) FROM task_records") == 0


@pytest.mark.tc("TC-25.11")
def test_verification_inputs_frozen_after_start_and_after_cancel(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    step = t.add_step()
    # before verification: both writes are legal
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = $2::jsonb WHERE id = $1", t.id, ARTIFACT) is None
    assert x.sqlstate("bp_orch", REC, t.id, step, "customer", "5001") is None
    t.to_verifying()
    s2 = t.add_step()
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[]'::jsonb WHERE id = $1", t.id) == "23514"
    assert x.sqlstate("bp_orch", REC, t.id, s2, "job", "7") == "23514"
    t.to_cancelled()
    s3 = t.add_step()
    assert x.sqlstate("bp_orch", "UPDATE tasks SET created_records = '[]'::jsonb WHERE id = $1", t.id) == "23514"
    assert x.sqlstate("bp_orch", REC, t.id, s3, "invoice", "8") == "23514"
    assert x.val("bp_owner", "SELECT count(*) FROM task_records WHERE task_id = $1", t.id) == 1


@pytest.mark.tc("TC-25.10")
def test_task_records_insert_only_and_unique(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    a, b = t.add_step(), t.add_step()
    assert x.sqlstate("bp_orch", REC, t.id, a, "customer", "900") is None
    # update and delete are denied for bp_orch (privileges) and by the guard for the owner
    assert x.sqlstate("bp_orch", "UPDATE task_records SET record_id = '901' WHERE task_id = $1", t.id) == "42501"
    assert x.sqlstate("bp_orch", "DELETE FROM task_records WHERE task_id = $1", t.id) == "42501"
    assert x.sqlstate("bp_owner", "UPDATE task_records SET record_id = '901' WHERE task_id = $1", t.id) == "42501"
    assert x.sqlstate("bp_owner", "DELETE FROM task_records WHERE task_id = $1", t.id) == "42501"
    assert x.sqlstate("bp_owner", "TRUNCATE task_records") == "42501"
    # uniqueness: same step, same (task, kind), same (kind, record id) across two tasks
    assert x.sqlstate("bp_orch", REC, t.id, a, "job", "5") == "23505"
    assert x.sqlstate("bp_orch", REC, t.id, b, "customer", "901") == "23505"
    t2 = scn.task(state="RUNNING")
    assert x.sqlstate("bp_orch", REC, t2.id, t2.add_step(), "customer", "900") == "23505"
    # the verifier reads only; bp_api writes nothing
    assert x.sqlstate("bp_verifier", REC, t.id, b, "job", "6") == "42501"
    assert x.sqlstate("bp_api", REC, t.id, b, "job", "6") == "42501"
    assert x.sqlstate("bp_verifier", "SELECT kind, record_id FROM task_records") is None
    assert x.val("bp_owner", "SELECT count(*) FROM task_records") == 1


def _call_sql(purpose, outcome, with_step):
    return ("INSERT INTO model_calls (task_id, step_id, outcome, purpose, provider, model, prompt_template_version, temperature, attempts, request_sha256) "
            f"VALUES ($1, $2, '{outcome}', '{purpose}', 'scripted', 'm', 'v1', 0, 1, repeat('a', 64))")


@pytest.mark.tc("TC-13.13")
def test_cross_task_steps_and_model_call_outcome_matrix(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    other = scn.task(state="RUNNING")
    foreign = other.add_step()
    # composite FKs refuse a step of another task: approvals, audit_events (through audit_append) and model_calls
    assert x.sqlstate("bp_orch", "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at) VALUES ($1, $2, 'sensitive_action', repeat('a', 64), 's', '{}'::jsonb, now() + interval '1 hour')", t.id, foreign) == "23503"
    assert x.sqlstate("bp_orch", "SELECT audit_append($1, $1, $2, 'agent', 'action.proposed', '{}'::jsonb, NULL)", t.id, foreign) == "23503"
    assert x.sqlstate("bp_orch", _call_sql("next_action", "step", True), t.id, foreign) == "23503"
    # outcome matrix: 5 outcomes x 2 purposes x step null or not. A step of the same task is used for the non-null case.
    mine = t.add_step()
    legal = {("param_extraction", "extraction", False), ("param_extraction", "provider_error", False),
             ("next_action", "step", True), ("next_action", "provider_error", False),
             ("next_action", "plan_exhausted", False), ("next_action", "discarded", False)}
    outcomes = ("step", "provider_error", "plan_exhausted", "extraction", "discarded")
    accepted, rejected = set(), set()
    for purpose, outcome, with_step in itertools.product(("param_extraction", "next_action"), outcomes, (False, True)):
        step = None
        if with_step:
            step = t.add_step() if (purpose, outcome) != ("next_action", "step") else mine
        st = x.sqlstate("bp_orch", _call_sql(purpose, outcome, with_step), t.id, step)
        (accepted if st is None else rejected).add((purpose, outcome, with_step))
        if st is not None:
            assert st == "23514", (purpose, outcome, with_step, st)
    assert accepted == legal, accepted ^ legal
    assert len(rejected) == 20 - len(legal)


@pytest.mark.tc("TC-25.8")
def test_composite_fk_rejects_foreign_steps(scn, SQLX):
    x = SQLX
    t, other = scn.task(state="RUNNING"), scn.task(state="RUNNING")
    foreign = other.add_step()
    for sql, args in (
        ("INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at) VALUES ($1, $2, 'sensitive_action', repeat('b', 64), 's', '{}'::jsonb, now() + interval '1 hour')", (t.id, foreign)),
        ("SELECT audit_append($1, $1, $2, 'system', 'action.validated', '{}'::jsonb, NULL)", (t.id, foreign)),
        (_call_sql("next_action", "step", True), (t.id, foreign)),
    ):
        assert x.sqlstate("bp_orch", sql, *args) == "23503", sql[:40]
    assert x.val("bp_owner", "SELECT count(*) FROM audit_events WHERE step_id = $1", foreign) == 0
    # a step of the same task works for each (positive control)
    mine = t.add_step()
    assert x.sqlstate("bp_orch", "SELECT audit_append($1, $1, $2, 'system', 'action.validated', '{}'::jsonb, NULL)", t.id, mine) is None
    assert x.sqlstate("bp_orch", _call_sql("next_action", "step", True), t.id, mine) is None


@pytest.mark.tc("TC-D.20")
def test_model_calls_matrix_and_step_uniqueness(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    step = t.add_step()
    assert x.sqlstate("bp_orch", _call_sql("next_action", "step", True), t.id, step) is None
    assert x.sqlstate("bp_orch", _call_sql("next_action", "step", True), t.id, step) == "23505"  # model_calls_step_uq
    assert "model_calls_step_uq" in x.message("bp_orch")
    # illegal pairings
    assert x.sqlstate("bp_orch", _call_sql("param_extraction", "step", True), t.id, t.add_step()) == "23514"
    assert x.sqlstate("bp_orch", _call_sql("next_action", "extraction", False), t.id, None) == "23514"
    assert x.sqlstate("bp_orch", _call_sql("next_action", "step", False), t.id, None) == "23514"
    # CHECKs on the other columns: temperature range, attempts range, provider list
    base = ("INSERT INTO model_calls (task_id, outcome, purpose, provider, model, prompt_template_version, temperature, attempts, request_sha256) "
            "VALUES ($1, 'provider_error', 'next_action', $2, 'm', 'v1', $3, $4, repeat('a', 64))")
    assert x.sqlstate("bp_orch", base, t.id, "scripted", 0.21, 1) == "23514"
    assert x.sqlstate("bp_orch", base, t.id, "scripted", 0.2, 4) == "23514"
    assert x.sqlstate("bp_orch", base, t.id, "other", 0.1, 1) == "23514"
    assert x.sqlstate("bp_orch", base, t.id, "anthropic", 0.2, 3) is None
    # the redacted payload columns are the only updatable ones
    assert x.sqlstate("bp_orch", "UPDATE model_calls SET request_redacted = NULL, payloads_purged_at = now() WHERE task_id = $1", t.id) is None
    assert x.sqlstate("bp_orch", "UPDATE model_calls SET model = 'x' WHERE task_id = $1", t.id) == "42501"


@pytest.mark.tc("TC-D.29")
def test_task_steps_checks_and_idempotent_transitions(scn, SQLX):
    x = SQLX
    t = scn.task(state="RUNNING")
    ins = ("INSERT INTO task_steps (task_id, seq, action_type, action_schema_version, proposed_action, validation_result, state) "
           "VALUES ($1, $2, 'click', '1', '{}'::jsonb, $3::validation_result, $4::step_state)")
    # steps_invalid_iff_state
    assert x.sqlstate("bp_orch", ins, t.id, 1, "invalid", "proposed") == "23514"
    assert x.sqlstate("bp_orch", ins, t.id, 1, "valid", "invalid") == "23514"
    assert x.sqlstate("bp_orch", ins, t.id, 1, "invalid", "invalid") is None
    assert x.sqlstate("bp_orch", ins, t.id, 2, "valid", "proposed") is None
    # UNIQUE (task_id, seq): a retried transaction cannot double-append
    assert x.sqlstate("bp_orch", ins, t.id, 2, "valid", "proposed") == "23505"
    assert x.val("bp_owner", "SELECT count(*) FROM task_steps WHERE task_id = $1", t.id) == 2
    # UNIQUE (task_id, id) exists as the FK target of approvals / task_records / audit events / model_calls
    assert x.val("bp_owner", "SELECT count(*) FROM pg_constraint WHERE conrelid = 'task_steps'::regclass AND contype = 'u' AND pg_get_constraintdef(oid) IN ('UNIQUE (task_id, id)', 'UNIQUE (task_id, seq)')") == 2
    # the state transition 'proposed' -> terminal touches exactly the intended row, once
    sid = x.val("bp_owner", "SELECT id FROM task_steps WHERE task_id = $1 AND seq = 2", t.id)
    first = x.run("bp_orch", "UPDATE task_steps SET state = 'failed', finished_at = now() WHERE id = $1 AND state = 'proposed' RETURNING id", sid)
    retry = x.run("bp_orch", "UPDATE task_steps SET state = 'failed', finished_at = now() WHERE id = $1 AND state = 'proposed' RETURNING id", sid)
    assert [r["id"] for r in first] == [sid] and retry == []
    assert x.val("bp_owner", "SELECT count(*) FROM task_steps WHERE task_id = $1 AND state = 'failed'", t.id) == 1
    # the other step is untouched
    assert x.val("bp_owner", "SELECT state FROM task_steps WHERE task_id = $1 AND seq = 1", t.id) == "invalid"
    assert isinstance(uuid.uuid4(), uuid.UUID)
