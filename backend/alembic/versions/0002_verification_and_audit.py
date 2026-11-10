# ruff: noqa: E501, S608
"""verification reports, audit chain, audit_append allowlist, verifier_complete (DB schema 3.8-3.10)

Revision ID: 0002
Revises: 0001
"""

from alembic import op
from browserpilot.db.sqlscript import run_script
from sqlalchemy import text as sa_text

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Event-type allowlist (DB 3.9a). S1 seeds the complete table: it is derived once from the spec and is
# small; S2 verifies it against the full AuditEventType list in contracts/reasons.py.
POLICY_ROWS = [
    # bp_api
    ("bp_api", "task.created", "user"),
    ("bp_api", "task.duplicate_suppressed", "system"),
    ("bp_api", "task.cancel_requested", "user"),
    ("bp_api", "task.cancel_requested", "system"),
    ("bp_api", "task.state_changed", "user"),
    ("bp_api", "auth.login_succeeded", "user"),
    ("bp_api", "auth.login_succeeded", "system"),
    ("bp_api", "auth.login_failed", "user"),
    ("bp_api", "auth.login_failed", "system"),
    ("bp_api", "auth.login_throttled", "user"),
    ("bp_api", "auth.login_throttled", "system"),
    ("bp_api", "auth.logout", "user"),
    ("bp_api", "auth.logout", "system"),
    ("bp_api", "access.denied", "user"),
    ("bp_api", "audit.exported", "user"),
    ("bp_api", "redaction.applied", "system"),
    # bp_orch
    ("bp_orch", "task.params_extracted", "system"),
    ("bp_orch", "task.state_changed", "system"),
    ("bp_orch", "task.flagged_for_review", "system"),
    ("bp_orch", "task.verification_overdue", "system"),
    ("bp_orch", "model.called", "agent"),
    ("bp_orch", "action.proposed", "agent"),
    ("bp_orch", "action.validated", "system"),
    ("bp_orch", "action.dispatched", "system"),
    ("bp_orch", "action.executed", "worker"),
    ("bp_orch", "approval.requested", "system"),
    ("bp_orch", "approval.payload_mismatch", "system"),
    ("bp_orch", "redaction.applied", "system"),
    ("bp_orch", "safety.violation", "system"),
    ("bp_orch", "snapshot.purged", "system"),
    ("bp_orch", "system.startup_recovery", "system"),
    ("bp_orch", "system.find_customer", "system"),
    ("bp_orch", "system.profiles_synced", "system"),
    # bp_verifier: no EXECUTE grant today; rows kept so a future grant cannot widen the set
    ("bp_verifier", "verification.completed", "verifier"),
    ("bp_verifier", "safety.violation", "verifier"),
    ("bp_verifier", "task.state_changed", "verifier"),
]

SQL_TABLES = r"""
-- 3.8 verification_reports
CREATE TABLE verification_reports (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id          uuid NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE RESTRICT,
  scope            text NOT NULL CHECK (scope IN ('customer','job','invoice')),
  overall          verification_overall NOT NULL,
  safety_violation boolean NOT NULL DEFAULT false,
  checks           jsonb NOT NULL,
  verifier_identity text NOT NULL,
  started_at       timestamptz NOT NULL,
  completed_at     timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT vr_violation_implies_fail CHECK (NOT safety_violation OR overall = 'fail'),
  CONSTRAINT vr_checks_array CHECK (jsonb_typeof(checks) = 'array'),
  CONSTRAINT vr_pass_all_checks_pass CHECK (overall <> 'pass' OR (
    jsonb_typeof(checks) = 'array' AND jsonb_array_length(checks) > 0
    AND NOT jsonb_path_exists(checks, '$[*] ? (@.status != "pass")')))
);

CREATE FUNCTION vr_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'verification reports are immutable' USING ERRCODE = 'insufficient_privilege'; END $$;
CREATE TRIGGER vr_immutable_trg BEFORE UPDATE OR DELETE ON verification_reports
  FOR EACH ROW EXECUTE FUNCTION vr_immutable();
CREATE TRIGGER vr_no_truncate_trg BEFORE TRUNCATE ON verification_reports
  FOR EACH STATEMENT EXECUTE FUNCTION vr_immutable();
ALTER TABLE verification_reports ENABLE ALWAYS TRIGGER vr_immutable_trg;
ALTER TABLE verification_reports ENABLE ALWAYS TRIGGER vr_no_truncate_trg;

-- S2 hardening (TC-7.12, TC-S.22): the only insert path is verifier_complete, whose owner is bp_verify_definer.
-- Grants alone leave bp_owner (the table owner) able to INSERT a report; this trigger closes that.
CREATE FUNCTION vr_insert_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF current_user <> 'bp_verify_definer' THEN
    RAISE EXCEPTION 'verification reports are written only by verifier_complete' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER vr_insert_guard_trg BEFORE INSERT ON verification_reports
  FOR EACH ROW EXECUTE FUNCTION vr_insert_guard();
ALTER TABLE verification_reports ENABLE ALWAYS TRIGGER vr_insert_guard_trg;

-- 3.9 audit_chains, audit_events
CREATE TABLE audit_chains (
  chain_id  uuid PRIMARY KEY,
  last_seq  bigint NOT NULL CHECK (last_seq >= 0),
  last_hash bytea  NOT NULL CHECK (octet_length(last_hash) = 32)
);

CREATE TABLE audit_events (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  chain_id      uuid        NOT NULL,
  task_id       uuid        REFERENCES tasks(id) ON DELETE RESTRICT,
  step_id       uuid,
  seq           bigint      NOT NULL CHECK (seq >= 1),
  actor         actor_type  NOT NULL,
  actor_user_id uuid        REFERENCES users(id) ON DELETE RESTRICT,
  event_type    audit_event_type NOT NULL,
  payload       jsonb       NOT NULL,
  prev_hash     bytea       NOT NULL CHECK (octet_length(prev_hash) = 32),
  hash          bytea       NOT NULL CHECK (octet_length(hash) = 32),
  created_at    timestamptz NOT NULL,
  CONSTRAINT audit_chain_seq_uq UNIQUE (chain_id, seq),
  CONSTRAINT audit_task_chain   CHECK (task_id IS NULL OR chain_id = task_id),
  CONSTRAINT audit_user_actor   CHECK (actor_user_id IS NULL OR actor = 'user'),
  CONSTRAINT audit_payload_obj  CHECK (jsonb_typeof(payload) = 'object'),
  CONSTRAINT audit_step_fk      FOREIGN KEY (task_id, step_id) REFERENCES task_steps (task_id, id) ON DELETE RESTRICT
);
CREATE INDEX audit_task_seq_idx   ON audit_events (task_id, seq) WHERE task_id IS NOT NULL;
CREATE INDEX audit_type_time_idx  ON audit_events (event_type, created_at);
CREATE INDEX audit_actor_time_idx ON audit_events (actor, created_at);
CREATE INDEX audit_time_idx       ON audit_events (created_at, id);
CREATE INDEX audit_step_idx       ON audit_events (step_id) WHERE step_id IS NOT NULL;

-- layer 1: privileges
REVOKE ALL ON audit_events, audit_chains FROM PUBLIC, bp_api, bp_orch, bp_verifier, bp_verify_definer;

-- layer 2: triggers
CREATE FUNCTION audit_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = 'insufficient_privilege'; END $$;
CREATE TRIGGER audit_no_update_delete BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_immutable();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_events
  FOR EACH STATEMENT EXECUTE FUNCTION audit_immutable();
ALTER TABLE audit_events ENABLE ALWAYS TRIGGER audit_no_update_delete;
ALTER TABLE audit_events ENABLE ALWAYS TRIGGER audit_no_truncate;

-- S2 hardening (TC-25.12): INSERT into audit_events and any DML on audit_chains is possible only inside audit_write,
-- which sets the transaction-local setting bp.audit_write for its own body. Grants alone leave the table owner able to insert or rewrite.
CREATE FUNCTION audit_write_only() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF current_setting('bp.audit_write', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION 'the audit tables are written only by audit_write' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER audit_events_insert_guard BEFORE INSERT ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_write_only();
CREATE TRIGGER audit_chains_write_guard BEFORE INSERT OR UPDATE OR DELETE ON audit_chains
  FOR EACH ROW EXECUTE FUNCTION audit_write_only();
CREATE TRIGGER audit_chains_no_truncate BEFORE TRUNCATE ON audit_chains
  FOR EACH STATEMENT EXECUTE FUNCTION audit_immutable();
ALTER TABLE audit_events ENABLE ALWAYS TRIGGER audit_events_insert_guard;
ALTER TABLE audit_chains ENABLE ALWAYS TRIGGER audit_chains_write_guard;
ALTER TABLE audit_chains ENABLE ALWAYS TRIGGER audit_chains_no_truncate;

-- 3.9a allowlist table
CREATE TABLE audit_type_policy (
  caller_role text NOT NULL, event_type audit_event_type NOT NULL, actor actor_type NOT NULL,
  PRIMARY KEY (caller_role, event_type, actor)
);
REVOKE ALL ON audit_type_policy FROM PUBLIC, bp_api, bp_orch, bp_verifier, bp_verify_definer
"""

SQL_FUNCTIONS = r"""
-- layer 3: the single write path
CREATE FUNCTION audit_write(
  p_chain uuid, p_task uuid, p_step uuid, p_actor actor_type,
  p_type audit_event_type, p_payload jsonb, p_user uuid DEFAULT NULL
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  v_seq bigint; v_prev bytea; v_hash bytea; v_id bigint;
  v_now timestamptz := clock_timestamp();
BEGIN
  IF p_task IS NOT NULL AND p_chain <> p_task THEN
    RAISE EXCEPTION 'audit chain must equal task id' USING ERRCODE = 'check_violation';
  END IF;
  PERFORM set_config('bp.audit_write', 'on', true);   -- opens the audit_write_only triggers for this function body
  INSERT INTO public.audit_chains (chain_id, last_seq, last_hash)
    VALUES (p_chain, 0, decode(repeat('00', 32), 'hex'))
    ON CONFLICT (chain_id) DO NOTHING;
  UPDATE public.audit_chains SET last_seq = last_seq + 1
   WHERE chain_id = p_chain
   RETURNING last_seq, last_hash INTO v_seq, v_prev;
  v_hash := sha256(v_prev || convert_to(
      jsonb_build_array(p_chain, v_seq, p_task, p_step, p_actor::text, p_type::text, p_user, p_payload,
        to_char(v_now AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))::text, 'UTF8'));
  INSERT INTO public.audit_events (chain_id, task_id, step_id, seq, actor, actor_user_id, event_type,
                            payload, prev_hash, hash, created_at)
    VALUES (p_chain, p_task, p_step, v_seq, p_actor, p_user, p_type, p_payload, v_prev, v_hash, v_now)
    RETURNING id INTO v_id;
  UPDATE public.audit_chains SET last_hash = v_hash WHERE chain_id = p_chain;
  PERFORM set_config('bp.audit_write', 'off', true);
  RETURN v_id;
END $$;

REVOKE ALL ON FUNCTION audit_write(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_write(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid) TO bp_owner, bp_verify_definer;

CREATE FUNCTION audit_append(
  p_chain uuid, p_task uuid, p_step uuid, p_actor actor_type,
  p_type audit_event_type, p_payload jsonb, p_user uuid DEFAULT NULL
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_caller text := session_user; v_ok boolean;
BEGIN
  SELECT EXISTS (SELECT 1 FROM public.audit_type_policy p
                  WHERE p.caller_role = v_caller AND p.event_type = p_type AND p.actor = p_actor) INTO v_ok;
  IF NOT v_ok THEN
    RAISE EXCEPTION 'audit event type % with actor % is not allowed for role %', p_type, p_actor, v_caller
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_caller = 'bp_orch' AND p_user IS NOT NULL THEN
    RAISE EXCEPTION 'bp_orch may only write a NULL actor_user_id' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_caller = 'bp_api' AND p_user IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM public.sessions s JOIN public.users u ON u.id = s.user_id
        WHERE s.user_id = p_user AND u.disabled = false AND s.revoked_at IS NULL
          AND s.idle_expires_at > now() AND s.absolute_expires_at > now()) THEN
    RAISE EXCEPTION 'actor_user_id must belong to a live session' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN public.audit_write(p_chain, p_task, p_step, p_actor, p_type, p_payload, p_user);
END $$;

REVOKE ALL ON FUNCTION audit_append(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_append(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid) TO bp_api, bp_orch;

CREATE FUNCTION audit_verify_chain(p_chain uuid)
RETURNS TABLE (ok boolean, events bigint, first_bad_seq bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r record; v_prev bytea := decode(repeat('00', 32), 'hex'); v_n bigint := 0; v_expect bytea;
BEGIN
  FOR r IN SELECT * FROM public.audit_events WHERE chain_id = p_chain ORDER BY seq LOOP
    v_n := v_n + 1;
    v_expect := sha256(v_prev || convert_to(
      jsonb_build_array(r.chain_id, r.seq, r.task_id, r.step_id, r.actor::text, r.event_type::text,
        r.actor_user_id, r.payload,
        to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))::text, 'UTF8'));
    IF r.seq <> v_n OR r.prev_hash <> v_prev OR r.hash <> v_expect THEN
      RETURN QUERY SELECT false, v_n, r.seq; RETURN;
    END IF;
    v_prev := r.hash;
  END LOOP;
  IF v_prev IS DISTINCT FROM (SELECT last_hash FROM public.audit_chains WHERE chain_id = p_chain) AND v_n > 0 THEN
    RETURN QUERY SELECT false, v_n, v_n + 1; RETURN;
  END IF;
  RETURN QUERY SELECT true, v_n, NULL::bigint;
END $$;
REVOKE ALL ON FUNCTION audit_verify_chain(uuid) FROM PUBLIC;

CREATE FUNCTION verifier_complete(
  p_task uuid, p_overall verification_overall, p_safety boolean,
  p_checks jsonb, p_identity text, p_started timestamptz
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_report uuid; v_to public.task_status; v_scope text;
BEGIN
  SELECT t.params->>'scope' INTO v_scope FROM public.tasks t WHERE t.id = p_task AND t.status = 'VERIFYING' FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  IF p_overall = 'pass' AND NOT (
       jsonb_path_exists(p_checks, '$[*] ? (@.record == "customer")')
       AND (v_scope = 'customer' OR jsonb_path_exists(p_checks, '$[*] ? (@.record == "job")'))
       AND (v_scope <> 'invoice' OR jsonb_path_exists(p_checks, '$[*] ? (@.record == "invoice")'))) THEN
    RAISE EXCEPTION 'a pass report must contain the required checks for scope %', v_scope USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO public.verification_reports (task_id, scope, overall, safety_violation, checks, verifier_identity, started_at)
    VALUES (p_task, v_scope, p_overall, p_safety, p_checks, p_identity, p_started)
    RETURNING id INTO v_report;
  v_to := CASE WHEN p_overall = 'pass' THEN 'SUCCEEDED' ELSE 'FAILED' END;
  UPDATE public.tasks SET status = v_to,
         failure_reason = CASE WHEN p_overall = 'pass' THEN NULL ELSE 'VERIFICATION_FAILED'::public.failure_reason END,
         metrics = metrics || jsonb_build_object('verification_result', p_overall::text)
   WHERE id = p_task;
  PERFORM public.audit_write(p_task, p_task, NULL, 'verifier', 'verification.completed',
          jsonb_build_object('report_id', v_report, 'overall', p_overall::text,
                             'safety_violation', p_safety, 'scope', v_scope), NULL);
  IF p_safety THEN
    PERFORM public.audit_write(p_task, p_task, NULL, 'verifier', 'safety.violation',
            jsonb_build_object('kind', 'non_draft_invoice'), NULL);
  END IF;
  PERFORM public.audit_write(p_task, p_task, NULL, 'verifier', 'task.state_changed',
          jsonb_build_object('from', 'VERIFYING', 'to', v_to::text,
            'reason_code', CASE WHEN p_overall = 'pass' THEN NULL ELSE 'VERIFICATION_FAILED' END,
            'trigger', 'verifier'), NULL);
  RETURN true;
END $$;

-- ALTER FUNCTION ... OWNER TO needs: bp_owner can SET ROLE to the new owner (it holds ADMIN OPTION from the
-- init script, so it grants itself SET for this statement only) and the new owner holds CREATE on the schema.
REVOKE ALL ON FUNCTION verifier_complete(uuid,verification_overall,boolean,jsonb,text,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION verifier_complete(uuid,verification_overall,boolean,jsonb,text,timestamptz) TO bp_verifier;
GRANT bp_verify_definer TO bp_owner WITH SET TRUE;
GRANT CREATE ON SCHEMA public TO bp_verify_definer;
ALTER FUNCTION verifier_complete(uuid,verification_overall,boolean,jsonb,text,timestamptz) OWNER TO bp_verify_definer;
REVOKE CREATE ON SCHEMA public FROM bp_verify_definer"""

CHECK_MEMBERSHIP = r"""
DO $$
BEGIN
  IF NOT pg_has_role(current_user, 'bp_verify_definer', 'MEMBER') THEN
    RAISE EXCEPTION 'bp_owner must hold ADMIN OPTION on bp_verify_definer (granted by infra/postgres/init/01-roles.sh)';
  END IF;
END $$
"""

DROP_MEMBERSHIP = "REVOKE bp_verify_definer FROM bp_owner"


def upgrade() -> None:
    bind = op.get_bind()
    run_script(bind, SQL_TABLES)
    bind.execute(
        sa_text("INSERT INTO audit_type_policy (caller_role, event_type, actor) "
                "VALUES (:caller_role, :event_type, :actor)"),
        [{"caller_role": r, "event_type": e, "actor": a} for r, e, a in POLICY_ROWS],
    )
    run_script(bind, CHECK_MEMBERSHIP)
    run_script(bind, SQL_FUNCTIONS)
    bind.exec_driver_sql(DROP_MEMBERSHIP)


def downgrade() -> None:
    # Intentional one-way guard (design: docs/design/browserpilot-mvp_database_schema.md §Downgrades):
    # production rollback is a forward fix. RuntimeError, not NotImplementedError — this refusal is
    # the finished behavior of the migration, not an unimplemented code path.
    raise RuntimeError(
        "0002 is not downgradable: ownership of verifier_complete was handed to bp_verify_definer and "
        "the role membership that allowed it is dropped. Recreate the database instead."
    )
