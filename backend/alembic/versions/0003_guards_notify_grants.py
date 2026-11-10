# ruff: noqa: E501, S608
"""guards, notify triggers, approval functions, grants (DB schema 3.3.1, 3.6a, 3.7, 4)

The SQL below is transcribed verbatim from docs/design/browserpilot-mvp_database_schema.md (tasks_guard with
per-edge failure reasons and the bp_owner exception, tasks/approvals insert guards ENABLE ALWAYS,
approval_decide/expire/cancel_pending, notify triggers). The only additions are marked "0003 addition".

Revision ID: 0003
Revises: 0002
"""

from alembic import op
from browserpilot.db.sqlscript import run_script

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

GUARDS = r"""
CREATE FUNCTION task_transition_allowed(o task_status, n task_status) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT (o, n) IN (
    ('PENDING','RUNNING'),('PENDING','FAILED'),('PENDING','CANCELLED'),
    ('RUNNING','AWAITING_APPROVAL'),('RUNNING','VERIFYING'),('RUNNING','FAILED'),('RUNNING','CANCELLED'),
    ('AWAITING_APPROVAL','RUNNING'),('AWAITING_APPROVAL','FAILED'),('AWAITING_APPROVAL','CANCELLED'),
    ('VERIFYING','SUCCEEDED'),('VERIFYING','FAILED'),('VERIFYING','CANCELLED'))
$$;

CREATE FUNCTION tasks_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  -- Terminal rows: identity, outcome, and expected-value columns are frozen.
  -- created_records (until verifying_started_at is set), needs_operator_review, metrics, step results
  -- may still be completed by an in-flight step (FR-52, FR-51).
  IF OLD.status IN ('SUCCEEDED','FAILED','CANCELLED') THEN
    IF NEW.status IS DISTINCT FROM OLD.status
       OR NEW.failure_reason IS DISTINCT FROM OLD.failure_reason
       OR NEW.params IS DISTINCT FROM OLD.params
       OR NEW.instruction IS DISTINCT FROM OLD.instruction
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.target_profile IS DISTINCT FROM OLD.target_profile
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
      RAISE EXCEPTION 'terminal task % is immutable', OLD.id USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  -- params are set once (FR-43) and never rewritten
  IF OLD.params IS NOT NULL AND NEW.params IS DISTINCT FROM OLD.params THEN
    RAISE EXCEPTION 'task params are immutable once set' USING ERRCODE = 'check_violation';
  END IF;

  -- B7 / round 2: the created-record list is frozen once verification has started. The key is
  -- verifying_started_at IS NOT NULL (not status = 'VERIFYING'), so a VERIFYING -> CANCELLED task stays frozen.
  IF NEW.created_records IS DISTINCT FROM OLD.created_records THEN
    IF OLD.verifying_started_at IS NOT NULL
       OR EXISTS (SELECT 1 FROM public.verification_reports r WHERE r.task_id = OLD.id) THEN
      RAISE EXCEPTION 'created_records is frozen from verification start onward' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF NEW.verifying_started_at IS DISTINCT FROM OLD.verifying_started_at
     AND NOT (OLD.status = 'RUNNING' AND NEW.status = 'VERIFYING' AND OLD.verifying_started_at IS NULL) THEN
    RAISE EXCEPTION 'verifying_started_at is set only by the RUNNING -> VERIFYING transition' USING ERRCODE = 'check_violation';
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status THEN
    IF NOT public.task_transition_allowed(OLD.status, NEW.status) THEN
      RAISE EXCEPTION 'illegal task transition % -> %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
    END IF;
    -- B1: the API role may only cancel; the orchestrator role may never cancel
    IF current_user = 'bp_api' AND NEW.status <> 'CANCELLED' THEN
      RAISE EXCEPTION 'the API role may only cancel a task' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF current_user = 'bp_orch' AND NEW.status = 'CANCELLED' THEN
      RAISE EXCEPTION 'the orchestrator role may not cancel a task' USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- verification outcomes may only be written by verifier_complete, whose owner is the
    -- dedicated bp_verify_definer role (B3): bp_owner, bp_api and bp_orch cannot write them
    IF OLD.status = 'VERIFYING' AND NEW.status IN ('SUCCEEDED','FAILED') THEN
      IF current_user <> 'bp_verify_definer' THEN
        RAISE EXCEPTION 'only the verifier function may complete verification' USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF NEW.status = 'FAILED' AND NEW.failure_reason IS DISTINCT FROM 'VERIFICATION_FAILED' THEN
        RAISE EXCEPTION 'verification failure must carry VERIFICATION_FAILED' USING ERRCODE = 'check_violation';
      END IF;
    END IF;
    -- FR-3 / SI-7: SUCCEEDED requires a pass report
    IF NEW.status = 'SUCCEEDED' AND NOT EXISTS
       (SELECT 1 FROM public.verification_reports r WHERE r.task_id = NEW.id AND r.overall = 'pass') THEN
      RAISE EXCEPTION 'SUCCEEDED requires a passing verification report' USING ERRCODE = 'check_violation';
    END IF;
    -- SI-17: failure reasons are legal per edge (PRD FR-2)
    -- PENDING -> FAILED: pre-browser reasons only (FR-44, FR-45, UC-2-E5, B9)
    IF OLD.status = 'PENDING' AND NEW.status = 'FAILED'
       AND NEW.failure_reason NOT IN ('INSUFFICIENT_TASK_DETAILS','UNSUPPORTED_REQUEST',
                                      'MODEL_PROVIDER_ERROR','INFRASTRUCTURE_UNAVAILABLE') THEN
      RAISE EXCEPTION 'invalid failure reason for a PENDING task' USING ERRCODE = 'check_violation';
    END IF;
    -- RUNNING -> FAILED: any FR-48 code except the event-bound ones that belong to other edges
    IF OLD.status = 'RUNNING' AND NEW.status = 'FAILED'
       AND NEW.failure_reason IN ('VERIFICATION_FAILED','APPROVAL_REJECTED','APPROVAL_EXPIRED',
                                  'UNSUPPORTED_REQUEST','INSUFFICIENT_TASK_DETAILS') THEN
      RAISE EXCEPTION 'invalid failure reason for a RUNNING task' USING ERRCODE = 'check_violation';
    END IF;
    -- AWAITING_APPROVAL -> FAILED: the approval outcomes, a lost worker, and (writable by bp_orch) an audit write failure or a
    -- non-'unknown context' keep-alive/transport failure after bounded retry
    IF OLD.status = 'AWAITING_APPROVAL' AND NEW.status = 'FAILED'
       AND NEW.failure_reason NOT IN ('APPROVAL_REJECTED','APPROVAL_EXPIRED','WORKER_INTERRUPTED',
                                      'AUDIT_WRITE_FAILED','INFRASTRUCTURE_UNAVAILABLE') THEN
      RAISE EXCEPTION 'invalid failure reason for an AWAITING_APPROVAL task' USING ERRCODE = 'check_violation';
    END IF;
    -- N1: APPROVAL_REJECTED / APPROVAL_EXPIRED on AWAITING_APPROVAL -> FAILED only inside approval_decide / approval_expire (bp_owner); bp_orch cannot fake them
    IF OLD.status = 'AWAITING_APPROVAL' AND NEW.status = 'FAILED'
       AND NEW.failure_reason IN ('APPROVAL_REJECTED','APPROVAL_EXPIRED') AND (current_user <> 'bp_owner' OR session_user = 'bp_owner') THEN
      RAISE EXCEPTION 'approval outcomes are set only by approval_decide / approval_expire' USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- AWAITING_APPROVAL -> RUNNING only inside approval_decide (SECURITY DEFINER, owned by bp_owner)
    IF OLD.status = 'AWAITING_APPROVAL' AND NEW.status = 'RUNNING' AND (current_user <> 'bp_owner' OR session_user = 'bp_owner') THEN
      RAISE EXCEPTION 'only approval_decide may move an AWAITING_APPROVAL task back to RUNNING' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'RUNNING' AND NEW.status = 'VERIFYING' THEN NEW.verifying_started_at := now(); END IF;
    IF NEW.status = 'RUNNING' AND OLD.started_at IS NULL THEN NEW.started_at := now(); END IF;
    IF NEW.status IN ('SUCCEEDED','FAILED','CANCELLED') THEN NEW.finished_at := now(); END IF;
  END IF;
  NEW.updated_at := now();
  RETURN NEW;
END $$;

CREATE TRIGGER tasks_guard_trg BEFORE UPDATE ON tasks
  FOR EACH ROW EXECUTE FUNCTION tasks_guard();
ALTER TABLE tasks ENABLE ALWAYS TRIGGER tasks_guard_trg;

CREATE FUNCTION tasks_no_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'tasks are never deleted' USING ERRCODE = 'insufficient_privilege'; END $$;
CREATE TRIGGER tasks_no_delete_trg BEFORE DELETE OR TRUNCATE ON tasks
  FOR EACH STATEMENT EXECUTE FUNCTION tasks_no_delete();
ALTER TABLE tasks ENABLE ALWAYS TRIGGER tasks_no_delete_trg;   -- S2: survives session_replication_role = replica (TC-25.2)

-- B2: a task can only be born as a fresh PENDING row; no role can insert a pre-succeeded or pre-failed task
CREATE FUNCTION tasks_insert_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF NEW.status <> 'PENDING'
     OR NEW.params IS NOT NULL OR NEW.params_schema_version IS NOT NULL
     OR NEW.failure_reason IS NOT NULL OR NEW.failure_detail IS NOT NULL
     OR NEW.finish_outcome IS NOT NULL OR NEW.summary_display IS NOT NULL
     OR NEW.started_at IS NOT NULL OR NEW.finished_at IS NOT NULL
     OR NEW.created_records <> '[]'::jsonb OR NEW.plan_state <> '{}'::jsonb OR NEW.metrics <> '{}'::jsonb
     OR NEW.step_count <> 0 OR NEW.consecutive_failures <> 0 OR NEW.approval_wait_seconds <> 0
     OR NEW.needs_operator_review OR NEW.needs_review_reason IS NOT NULL OR NEW.relogin_used
     OR NEW.lease_owner IS NOT NULL OR NEW.lease_expires_at IS NOT NULL
     OR NEW.verify_lease_owner IS NOT NULL OR NEW.verify_lease_expires_at IS NOT NULL
     OR NEW.intake_lease_owner IS NOT NULL OR NEW.intake_lease_expires_at IS NOT NULL
     OR NEW.intake_attempts <> 0 OR NEW.intake_last_error IS NOT NULL
     OR NEW.verifying_started_at IS NOT NULL OR NEW.verification_overdue_at IS NOT NULL THEN
    RAISE EXCEPTION 'a task must be inserted as a fresh PENDING row' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER tasks_insert_guard_trg BEFORE INSERT ON tasks
  FOR EACH ROW EXECUTE FUNCTION tasks_insert_guard();
ALTER TABLE tasks ENABLE ALWAYS TRIGGER tasks_insert_guard_trg;

CREATE FUNCTION tasks_notify() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF TG_OP = 'INSERT' OR (NEW.status = 'PENDING' AND (OLD.params IS NULL) <> (NEW.params IS NULL)) THEN
    PERFORM pg_notify('task_pending', NEW.id::text);
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
    IF NEW.status = 'VERIFYING' THEN PERFORM pg_notify('task_verifying', NEW.id::text); END IF;
    -- round 2: terminal transitions (reject, expiry, cancel, failure) also wake the lease-holding run_task coroutine
    IF NEW.status IN ('SUCCEEDED','FAILED','CANCELLED') THEN PERFORM pg_notify('task_terminal', NEW.id::text); END IF;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER tasks_notify_trg AFTER INSERT OR UPDATE ON tasks
  FOR EACH ROW EXECUTE FUNCTION tasks_notify();

CREATE FUNCTION task_records_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF TG_OP <> 'INSERT' THEN
    RAISE EXCEPTION 'task_records is insert-only' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- no new record once verification has started or the task succeeded
  IF EXISTS (SELECT 1 FROM public.tasks t WHERE t.id = NEW.task_id AND (t.verifying_started_at IS NOT NULL OR t.status = 'SUCCEEDED'))
     OR EXISTS (SELECT 1 FROM public.verification_reports r WHERE r.task_id = NEW.task_id) THEN
    RAISE EXCEPTION 'task_records is frozen once verification has started' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER task_records_guard_trg BEFORE INSERT OR UPDATE OR DELETE ON task_records
  FOR EACH ROW EXECUTE FUNCTION task_records_guard();
ALTER TABLE task_records ENABLE ALWAYS TRIGGER task_records_guard_trg;
CREATE TRIGGER task_records_no_truncate_trg BEFORE TRUNCATE ON task_records
  FOR EACH STATEMENT EXECUTE FUNCTION task_records_guard();
ALTER TABLE task_records ENABLE ALWAYS TRIGGER task_records_no_truncate_trg;

CREATE FUNCTION approvals_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF OLD.status <> 'pending' THEN
    -- only consumed_at may change, once, NULL -> timestamp, on an approved row
    IF NEW.status <> OLD.status OR NEW.action_payload_hash <> OLD.action_payload_hash
       OR NEW.payload <> OLD.payload OR NEW.decided_by IS DISTINCT FROM OLD.decided_by
       OR NEW.decided_at IS DISTINCT FROM OLD.decided_at OR NEW.expires_at <> OLD.expires_at
       OR (OLD.consumed_at IS NOT NULL AND NEW.consumed_at IS DISTINCT FROM OLD.consumed_at) THEN
      RAISE EXCEPTION 'decided approval is immutable (single-use)' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.consumed_at IS DISTINCT FROM OLD.consumed_at THEN
      -- B1/B6: consumption is the orchestrator's, and only while the task is RUNNING
      IF current_user <> 'bp_orch' THEN
        RAISE EXCEPTION 'only the orchestrator role may consume an approval' USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF NOT EXISTS (SELECT 1 FROM public.tasks t WHERE t.id = NEW.task_id AND t.status = 'RUNNING') THEN
        RAISE EXCEPTION 'approval can be consumed only while its task is RUNNING' USING ERRCODE = 'check_violation';
      END IF;
    END IF;
  ELSE
    IF NEW.action_payload_hash <> OLD.action_payload_hash OR NEW.payload <> OLD.payload
       OR NEW.task_id <> OLD.task_id OR NEW.step_id <> OLD.step_id THEN
      RAISE EXCEPTION 'approval payload is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> 'pending' THEN
      -- B1: leaving 'pending' is possible only inside the SECURITY DEFINER functions below
      -- (owned by bp_owner); bp_api and bp_orch have no UPDATE grant on status or decided_*
      IF current_user <> 'bp_owner' OR session_user = 'bp_owner' THEN
        RAISE EXCEPTION 'approval status changes only through approval_decide, approval_expire, approval_cancel_pending'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF NEW.status IN ('approved','rejected') THEN
        IF (SELECT u.role FROM public.users u WHERE u.id = NEW.decided_by AND NOT u.disabled) IS DISTINCT FROM 'operator' THEN
          RAISE EXCEPTION 'only an operator may decide an approval' USING ERRCODE = 'insufficient_privilege';
        END IF;
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER approvals_guard_trg BEFORE UPDATE ON approvals
  FOR EACH ROW EXECUTE FUNCTION approvals_guard();
ALTER TABLE approvals ENABLE ALWAYS TRIGGER approvals_guard_trg;

-- B2: an approval is born pending, undecided, unconsumed, and only for a RUNNING task
CREATE FUNCTION approvals_insert_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF NEW.status <> 'pending' OR NEW.decided_by IS NOT NULL OR NEW.decided_at IS NOT NULL
     OR NEW.decision_reason IS NOT NULL OR NEW.consumed_at IS NOT NULL THEN
    RAISE EXCEPTION 'an approval must be inserted as a fresh pending row' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.tasks t WHERE t.id = NEW.task_id AND t.status = 'RUNNING') THEN
    RAISE EXCEPTION 'an approval can only be requested for a RUNNING task' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER approvals_insert_guard_trg BEFORE INSERT ON approvals
  FOR EACH ROW EXECUTE FUNCTION approvals_insert_guard();
ALTER TABLE approvals ENABLE ALWAYS TRIGGER approvals_insert_guard_trg;

-- wake-up hint for the orchestrator run loop (B6); the loop also polls
CREATE FUNCTION approvals_notify() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF OLD.status = 'pending' AND NEW.status IN ('approved','rejected','expired','cancelled') THEN   -- round 2: terminal outcomes wake the run coroutine too
    PERFORM pg_notify('approval_decided', NEW.task_id::text);
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER approvals_notify_trg AFTER UPDATE ON approvals
  FOR EACH ROW EXECUTE FUNCTION approvals_notify();

CREATE FUNCTION approval_decide(
  p_session_token_hash bytea, p_csrf_hash bytea, p_approval uuid,
  p_decision text, p_hash char(64), p_reason text DEFAULT NULL
) RETURNS text   -- approved | rejected | already_decided | expired | cancelled | hash_mismatch
                 -- | not_awaiting | not_found | unauthenticated | forbidden
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE s record; a record; v_task uuid; v_tstatus public.task_status; v_status public.approval_status;
BEGIN
  IF p_decision NOT IN ('approve','reject') THEN
    RAISE EXCEPTION 'invalid decision' USING ERRCODE = 'check_violation';
  END IF;
  -- the live, unrevoked, unexpired operator session is re-validated here, in the database
  SELECT se.user_id, u.role AS user_role, se.role AS session_role INTO s
    FROM public.sessions se JOIN public.users u ON u.id = se.user_id
   WHERE se.token_hash = p_session_token_hash AND se.csrf_hash = p_csrf_hash
     AND se.revoked_at IS NULL AND se.idle_expires_at > now() AND se.absolute_expires_at > now()
     AND NOT u.disabled;
  IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
  -- both the current users.role and the role frozen on the session must be 'operator' (UC-23-EC1)
  IF s.user_role <> 'operator' OR s.session_role <> 'operator' THEN RETURN 'forbidden'; END IF;   -- the API audits access.denied

  SELECT task_id INTO v_task FROM public.approvals WHERE id = p_approval;
  IF NOT FOUND THEN RETURN 'not_found'; END IF;
  SELECT status INTO v_tstatus FROM public.tasks WHERE id = v_task FOR UPDATE;     -- lock order: task, then approval
  SELECT * INTO a FROM public.approvals WHERE id = p_approval FOR UPDATE;

  IF a.status = 'cancelled' THEN
    PERFORM public.audit_write(v_task, v_task, a.step_id, 'user', 'approval.invalid_attempt',
            jsonb_build_object('approval_id', a.id, 'attempt', 'cancelled'), s.user_id);
    RETURN 'cancelled';
  ELSIF a.status = 'expired' THEN                                    -- an expired approval answers 'expired', never 'already_decided'
    PERFORM public.audit_write(v_task, v_task, a.step_id, 'user', 'approval.invalid_attempt',
            jsonb_build_object('approval_id', a.id, 'attempt', 'expired'), s.user_id);
    RETURN 'expired';
  ELSIF a.status <> 'pending' THEN
    PERFORM public.audit_write(v_task, v_task, a.step_id, 'user', 'approval.invalid_attempt',
            jsonb_build_object('approval_id', a.id, 'attempt', 'already_decided'), s.user_id);
    RETURN 'already_decided';
  ELSIF v_tstatus <> 'AWAITING_APPROVAL' THEN
    RETURN 'not_awaiting';
  END IF;

  IF a.expires_at < now() THEN                                       -- DB clock; lazy expiry
    UPDATE public.approvals SET status = 'expired' WHERE id = a.id;
    UPDATE public.tasks SET status = 'FAILED', failure_reason = 'APPROVAL_EXPIRED',
           failure_detail = 'The approval expired before a decision was recorded.',
           approval_wait_seconds = approval_wait_seconds + ceil(extract(epoch FROM now() - a.requested_at))::int
     WHERE id = v_task;
    UPDATE public.task_steps SET state = 'failed' WHERE id = a.step_id AND state = 'awaiting_approval';
    PERFORM public.audit_write(v_task, v_task, a.step_id, 'system', 'approval.expired',
            jsonb_build_object('approval_id', a.id, 'why', 'late_decision'), NULL);
    PERFORM public.audit_write(v_task, v_task, NULL, 'system', 'task.state_changed',
            jsonb_build_object('from','AWAITING_APPROVAL','to','FAILED','reason_code','APPROVAL_EXPIRED','trigger','approval_decide'), NULL);
    RETURN 'expired';
  END IF;
  IF a.action_payload_hash <> p_hash THEN                            -- echo mismatch: 409, NO task failure
    PERFORM public.audit_write(v_task, v_task, a.step_id, 'user', 'approval.invalid_attempt',
            jsonb_build_object('approval_id', a.id, 'attempt', 'hash_mismatch'), s.user_id);
    RETURN 'hash_mismatch';
  END IF;

  v_status := CASE p_decision WHEN 'approve' THEN 'approved' ELSE 'rejected' END::public.approval_status;
  UPDATE public.approvals SET status = v_status, decided_by = s.user_id, decided_at = now(),   -- decided_by is never a parameter
         decision_reason = p_reason WHERE id = a.id;
  -- approval_decide itself performs AWAITING_APPROVAL -> RUNNING (approve) or -> FAILED (reject) in this
  -- decision transaction; the orchestrator's run_task coroutine is only woken (NOTIFY hint, 1 s poll).
  -- tasks_guard allows AWAITING_APPROVAL -> RUNNING only when current_user = 'bp_owner' (this function's owner).
  IF p_decision = 'approve' THEN
    UPDATE public.tasks SET status = 'RUNNING',
           approval_wait_seconds = approval_wait_seconds + ceil(extract(epoch FROM now() - a.requested_at))::int
     WHERE id = v_task;
    UPDATE public.task_steps SET state = 'approved' WHERE id = a.step_id AND state = 'awaiting_approval';
  ELSE
    UPDATE public.tasks SET status = 'FAILED', failure_reason = 'APPROVAL_REJECTED',
           failure_detail = 'The operator rejected the approval.',
           approval_wait_seconds = approval_wait_seconds + ceil(extract(epoch FROM now() - a.requested_at))::int
     WHERE id = v_task;
    UPDATE public.task_steps SET state = 'failed' WHERE id = a.step_id AND state = 'awaiting_approval';
  END IF;
  PERFORM public.audit_write(v_task, v_task, a.step_id, 'user', 'approval.decided',
          jsonb_build_object('approval_id', a.id, 'decision', p_decision, 'payload_hash', p_hash, 'reason', p_reason), s.user_id);
  PERFORM public.audit_write(v_task, v_task, NULL, 'user', 'task.state_changed',
          jsonb_build_object('from','AWAITING_APPROVAL','to', CASE WHEN p_decision='approve' THEN 'RUNNING' ELSE 'FAILED' END,
            'reason_code', CASE WHEN p_decision='approve' THEN NULL ELSE 'APPROVAL_REJECTED' END, 'trigger','approval_decide'), s.user_id);
  RETURN v_status::text;
END $$;
REVOKE ALL ON FUNCTION approval_decide(bytea,bytea,uuid,text,char,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approval_decide(bytea,bytea,uuid,text,char,text) TO bp_api;

CREATE FUNCTION approval_expire(p_approval uuid) RETURNS boolean   -- sweeper (bp_orch): expires a pending approval past expires_at and fails its task
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE a record; v_task uuid;
BEGIN
  SELECT task_id INTO v_task FROM public.approvals WHERE id = p_approval;
  IF NOT FOUND THEN RETURN false; END IF;
  PERFORM 1 FROM public.tasks WHERE id = v_task FOR UPDATE;
  SELECT * INTO a FROM public.approvals WHERE id = p_approval AND status = 'pending' AND expires_at < now() FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  UPDATE public.approvals SET status = 'expired' WHERE id = a.id;
  UPDATE public.tasks SET status = 'FAILED', failure_reason = 'APPROVAL_EXPIRED',
         failure_detail = 'The approval expired before a decision was recorded.',
         approval_wait_seconds = approval_wait_seconds + ceil(extract(epoch FROM now() - a.requested_at))::int
   WHERE id = v_task AND status = 'AWAITING_APPROVAL';
  UPDATE public.task_steps SET state = 'failed' WHERE id = a.step_id AND state = 'awaiting_approval';
  PERFORM public.audit_write(v_task, v_task, a.step_id, 'system', 'approval.expired',
          jsonb_build_object('approval_id', a.id, 'why', 'sweeper'), NULL);
  PERFORM public.audit_write(v_task, v_task, NULL, 'system', 'task.state_changed',
          jsonb_build_object('from','AWAITING_APPROVAL','to','FAILED','reason_code','APPROVAL_EXPIRED','trigger','sweeper'), NULL);
  RETURN true;
END $$;
REVOKE ALL ON FUNCTION approval_expire(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approval_expire(uuid) TO bp_orch;

CREATE FUNCTION approval_cancel_pending(p_task uuid, p_why text) RETURNS integer   -- called by the caller that just moved the task to CANCELLED or FAILED (task row already locked)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE r record; n integer := 0;
BEGIN
  IF p_why NOT IN ('task_cancelled','task_failed') THEN RAISE EXCEPTION 'bad reason' USING ERRCODE = 'check_violation'; END IF;
  -- round 2: only valid after the task has already been moved to CANCELLED or FAILED
  IF NOT EXISTS (SELECT 1 FROM public.tasks t WHERE t.id = p_task AND t.status IN ('CANCELLED','FAILED')) THEN
    RAISE EXCEPTION 'approval_cancel_pending requires a CANCELLED or FAILED task' USING ERRCODE = 'check_violation';
  END IF;
  FOR r IN SELECT id, step_id FROM public.approvals WHERE task_id = p_task AND status = 'pending' FOR UPDATE LOOP
    UPDATE public.approvals SET status = 'cancelled' WHERE id = r.id;
    UPDATE public.task_steps SET state = 'failed' WHERE id = r.step_id AND state = 'awaiting_approval';
    PERFORM public.audit_write(p_task, p_task, r.step_id, 'system', 'approval.cancelled',
            jsonb_build_object('approval_id', r.id, 'why', p_why), NULL);
    n := n + 1;
  END LOOP;
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION approval_cancel_pending(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION approval_cancel_pending(uuid,text) TO bp_api, bp_orch;

-- FR-46 / SI-15: at most one active task per profile, enforced by the database
CREATE UNIQUE INDEX tasks_one_active_per_profile
  ON tasks (target_profile) WHERE status IN ('RUNNING','AWAITING_APPROVAL','VERIFYING');
"""

GRANTS = r"""
-- Section 4. Existing functions lose their PUBLIC EXECUTE (extension functions such as citext's are excluded:
-- they must stay callable or every citext comparison would fail for the application roles).
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND p.proowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)   -- verifier_complete is owned by bp_verify_definer
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', r.sig);
  END LOOP;
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
DO $$
BEGIN
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC, bp_api, bp_orch, bp_verifier, bp_verify_definer', current_database());
END $$;

-- tasks_guard (invoker rights) calls this IMMUTABLE helper as the updating role, so every role that can
-- UPDATE tasks needs EXECUTE on it (the design doc's blanket REVOKE would otherwise break the trigger).
GRANT EXECUTE ON FUNCTION task_transition_allowed(task_status, task_status) TO bp_api, bp_orch, bp_verify_definer;

-- bp_api: operator-facing process
GRANT SELECT ON tasks, task_steps, approvals, snapshots, task_records, verification_reports, browser_profiles,
                audit_events, service_heartbeats, orchestrator_status TO bp_api;
GRANT SELECT ON alembic_version TO bp_api;
GRANT INSERT ON tasks TO bp_api;
GRANT UPDATE (status) ON tasks TO bp_api;
GRANT SELECT, UPDATE (last_login_at) ON users TO bp_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions, login_throttle TO bp_api;
GRANT EXECUTE ON FUNCTION audit_append(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid),
                          approval_decide(bytea,bytea,uuid,text,char,text),
                          approval_cancel_pending(uuid,text) TO bp_api;

-- bp_orch: orchestrator
GRANT SELECT ON tasks, browser_profiles, verification_reports, audit_events TO bp_orch;
GRANT UPDATE (status, failure_reason, failure_detail, params, params_schema_version, needs_operator_review,
              needs_review_reason, created_records, plan_state, approval_wait_seconds, step_count,
              consecutive_failures, relogin_used, finish_outcome, summary_display, metrics,
              lease_owner, lease_expires_at, intake_lease_owner, intake_lease_expires_at,
              intake_attempts, intake_last_error, verification_overdue_at) ON tasks TO bp_orch;
GRANT SELECT, INSERT, UPDATE ON task_steps TO bp_orch;
GRANT SELECT, INSERT ON approvals TO bp_orch;
GRANT UPDATE (consumed_at) ON approvals TO bp_orch;
GRANT SELECT, INSERT ON task_records TO bp_orch;
GRANT SELECT, INSERT, DELETE ON snapshots TO bp_orch;
GRANT SELECT, INSERT ON model_calls TO bp_orch;
GRANT SELECT, INSERT, UPDATE ON orchestrator_status TO bp_orch;
GRANT UPDATE (request_redacted, response_redacted, payloads_purged_at) ON model_calls TO bp_orch;
GRANT EXECUTE ON FUNCTION audit_append(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid),
                          approval_expire(uuid),
                          approval_cancel_pending(uuid,text) TO bp_orch;

-- bp_verifier
GRANT SELECT (id, status, target_profile, params, verify_lease_owner, verify_lease_expires_at) ON tasks TO bp_verifier;
GRANT UPDATE (verify_lease_owner, verify_lease_expires_at) ON tasks TO bp_verifier;
GRANT SELECT ON task_records TO bp_verifier;
GRANT SELECT, INSERT, UPDATE (instance, beat_at) ON service_heartbeats TO bp_verifier;
-- (EXECUTE on verifier_complete -> bp_verifier is granted in 0002, before its ownership moved to bp_verify_definer)

-- bp_verify_definer (NOLOGIN; owns verifier_complete only)
GRANT SELECT, UPDATE (status, failure_reason, metrics) ON tasks TO bp_verify_definer;
GRANT SELECT, INSERT ON verification_reports TO bp_verify_definer;
GRANT EXECUTE ON FUNCTION audit_write(uuid,uuid,uuid,actor_type,audit_event_type,jsonb,uuid) TO bp_verify_definer
"""


def upgrade() -> None:
    bind = op.get_bind()
    run_script(bind, GUARDS)
    run_script(bind, GRANTS)


def downgrade() -> None:
    # Intentional one-way guard (design: docs/design/browserpilot-mvp_database_schema.md §Downgrades);
    # RuntimeError marks a deliberate refusal, not an unimplemented path.
    raise RuntimeError("0003 is not downgradable; recreate the database instead.")
