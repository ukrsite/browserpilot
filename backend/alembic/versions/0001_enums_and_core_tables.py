# ruff: noqa: E501, S608
"""enums and core tables (DB schema 2, 3.1-3.7 tables)

Revision ID: 0001
Revises:
"""

from alembic import op
from browserpilot.db.sqlscript import run_script

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

PRECHECK = r"""
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['bp_owner','bp_verify_definer','bp_api','bp_orch','bp_verifier'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      RAISE EXCEPTION 'role % does not exist: run infra/postgres/init/01-roles.sh first (DB schema 8.1)', r;
    END IF;
  END LOOP;
  IF current_user <> 'bp_owner' THEN
    RAISE EXCEPTION 'migrations must run as bp_owner (current_user = %)', current_user;
  END IF;
END $$
"""

SQL = r"""
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TYPE task_status AS ENUM
  ('PENDING','RUNNING','AWAITING_APPROVAL','VERIFYING','SUCCEEDED','FAILED','CANCELLED');

CREATE TYPE failure_reason AS ENUM (
  'HUMAN_INTERVENTION_REQUIRED','APPROVAL_REJECTED','APPROVAL_EXPIRED','APPROVAL_PAYLOAD_MISMATCH',
  'VERIFICATION_FAILED','WORKER_INTERRUPTED','STEP_LIMIT_EXCEEDED','TIME_LIMIT_EXCEEDED',
  'CONSECUTIVE_FAILURES_EXCEEDED','AUDIT_WRITE_FAILED','MODEL_PROVIDER_ERROR','AMBIGUOUS_CUSTOMER',
  'PLAN_EXHAUSTED','AGENT_CANNOT_COMPLETE','UNSUPPORTED_REQUEST','INSUFFICIENT_TASK_DETAILS',
  'LOGIN_FAILED','MOCK_APP_ERROR','INFRASTRUCTURE_UNAVAILABLE');

CREATE TYPE user_role          AS ENUM ('operator','auditor');
CREATE TYPE actor_type         AS ENUM ('user','agent','worker','verifier','system');
CREATE TYPE validation_result  AS ENUM ('valid','invalid');
CREATE TYPE policy_class       AS ENUM ('sensitive','non_sensitive');
CREATE TYPE step_state         AS ENUM
  ('proposed','invalid','awaiting_approval','approved','dispatched','succeeded','failed','outcome_unknown');
CREATE TYPE approval_kind      AS ENUM ('sensitive_action','agent_requested');
CREATE TYPE approval_status    AS ENUM ('pending','approved','rejected','expired','cancelled');
CREATE TYPE verification_overall AS ENUM ('pass','fail');
CREATE TYPE model_call_purpose AS ENUM ('param_extraction','next_action');

CREATE TYPE audit_event_type AS ENUM (
  'task.created','task.duplicate_suppressed','task.params_extracted','task.state_changed',
  'task.cancel_requested','task.flagged_for_review','task.verification_overdue',
  'model.called',
  'action.proposed','action.validated','action.dispatched','action.executed',
  'approval.requested','approval.decided','approval.expired','approval.cancelled',
  'approval.invalid_attempt','approval.payload_mismatch',
  'redaction.applied','safety.violation',
  'verification.completed',
  'auth.login_succeeded','auth.login_failed','auth.login_throttled','auth.logout',
  'access.denied','audit.exported','snapshot.purged',
  'system.startup_recovery','system.find_customer','system.profiles_synced');

-- 3.1 users, login_throttle, sessions
CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username      citext NOT NULL UNIQUE,
  password_hash text   NOT NULL,
  role          user_role NOT NULL,
  disabled      boolean NOT NULL DEFAULT false,
  last_login_at timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_username_len CHECK (char_length(username) BETWEEN 3 AND 64),
  CONSTRAINT users_hash_nonempty CHECK (char_length(password_hash) >= 20)
);

CREATE TABLE login_throttle (
  username_key  citext PRIMARY KEY,
  failed_count  integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  locked_until  timestamptz,
  updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash          bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
  csrf_hash           bytea NOT NULL CHECK (octet_length(csrf_hash) = 32),
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role                user_role NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_seen_at        timestamptz NOT NULL DEFAULT now(),
  idle_expires_at     timestamptz NOT NULL,
  absolute_expires_at timestamptz NOT NULL,
  revoked_at          timestamptz,
  ip                  inet,
  user_agent          text CHECK (char_length(user_agent) <= 256),
  CHECK (absolute_expires_at > created_at)
);
CREATE INDEX sessions_user_idx    ON sessions (user_id);
CREATE INDEX sessions_expiry_idx  ON sessions (absolute_expires_at);

-- 3.2 browser_profiles
CREATE FUNCTION profile_prefixes_valid(p text[]) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
  SELECT bool_and(x ~ '^/([A-Za-z0-9_.-]+/)*$' AND x !~ '\.\.') FROM unnest(p) AS x
$$;

CREATE TABLE browser_profiles (
  id                   text PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_]{2,40}$'),
  display_name         text NOT NULL,
  origin               text NOT NULL CHECK (origin ~ '^https?://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?$'),
  allowed_path_prefixes text[] NOT NULL
        CHECK (cardinality(allowed_path_prefixes) >= 1 AND profile_prefixes_valid(allowed_path_prefixes)),
  login_path           text NOT NULL CHECK (login_path LIKE '/%'),
  default_currency     char(3) NOT NULL CHECK (default_currency ~ '^[A-Z]{3}$'),
  credential_ref_names text[] NOT NULL,
  config               jsonb NOT NULL,
  config_sha256        char(64) NOT NULL,
  enabled              boolean NOT NULL DEFAULT true,
  created_at           timestamptz NOT NULL DEFAULT now(),
  updated_at           timestamptz NOT NULL DEFAULT now()
);

-- 3.3 tasks
CREATE TABLE tasks (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  instruction            text NOT NULL CHECK (char_length(btrim(instruction)) BETWEEN 1 AND 2000),
  target_profile         text NOT NULL REFERENCES browser_profiles(id) ON DELETE RESTRICT,
  status                 task_status NOT NULL DEFAULT 'PENDING',
  failure_reason         failure_reason,
  failure_detail         text CHECK (char_length(failure_detail) <= 1000),
  params                 jsonb,
  params_schema_version  text,
  limits                 jsonb NOT NULL,
  created_by             uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  idempotency_key        text,
  idempotency_request_hash char(64),
  needs_operator_review  boolean NOT NULL DEFAULT false,
  needs_review_reason    text CHECK (char_length(needs_review_reason) <= 500),
  created_records        jsonb NOT NULL DEFAULT '[]'::jsonb,
  plan_state             jsonb NOT NULL DEFAULT '{}'::jsonb,
  approval_wait_seconds  integer NOT NULL DEFAULT 0 CHECK (approval_wait_seconds >= 0),
  step_count             integer NOT NULL DEFAULT 0 CHECK (step_count >= 0),
  consecutive_failures   integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
  relogin_used           boolean NOT NULL DEFAULT false,
  finish_outcome         text CHECK (finish_outcome IN ('completed','cannot_complete')),
  summary_display        text CHECK (char_length(summary_display) <= 1000),
  metrics                jsonb NOT NULL DEFAULT '{}'::jsonb,
  lease_owner            text,
  lease_expires_at       timestamptz,
  intake_lease_owner     text,
  intake_lease_expires_at timestamptz,
  intake_attempts        smallint NOT NULL DEFAULT 0 CHECK (intake_attempts BETWEEN 0 AND 3),
  intake_last_error      text CHECK (intake_last_error IN ('provider','malformed')),
  verifying_started_at   timestamptz,
  verification_overdue_at timestamptz,
  verify_lease_owner     text,
  verify_lease_expires_at timestamptz,
  started_at             timestamptz,
  finished_at            timestamptz,
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),

  CONSTRAINT tasks_failed_has_one_code   CHECK ((status = 'FAILED') = (failure_reason IS NOT NULL)),
  CONSTRAINT tasks_finished_iff_terminal CHECK ((status IN ('SUCCEEDED','FAILED','CANCELLED')) = (finished_at IS NOT NULL)),
  CONSTRAINT tasks_params_before_run     CHECK (status IN ('PENDING','FAILED','CANCELLED') OR params IS NOT NULL),
  CONSTRAINT tasks_idem_pair             CHECK ((idempotency_key IS NULL) = (idempotency_request_hash IS NULL)),
  CONSTRAINT tasks_idem_len              CHECK (idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 128),
  CONSTRAINT tasks_created_records_array CHECK (jsonb_typeof(created_records) = 'array'),
  CONSTRAINT tasks_review_reason         CHECK (needs_operator_review OR needs_review_reason IS NULL),
  CONSTRAINT tasks_interrupted_flagged   CHECK (failure_reason IS DISTINCT FROM 'WORKER_INTERRUPTED' OR needs_operator_review),
  CONSTRAINT tasks_verifying_ts          CHECK (status NOT IN ('VERIFYING','SUCCEEDED') OR verifying_started_at IS NOT NULL),
  CONSTRAINT tasks_plan_state_obj        CHECK (jsonb_typeof(plan_state) = 'object'),
  CONSTRAINT tasks_intake_lease_pair     CHECK ((intake_lease_owner IS NULL) = (intake_lease_expires_at IS NULL)),
  CONSTRAINT tasks_verify_needs_completed CHECK (status NOT IN ('VERIFYING','SUCCEEDED') OR finish_outcome IS NOT DISTINCT FROM 'completed'),   -- NULL must fail, not pass
  CONSTRAINT tasks_limits_shape CHECK (
    jsonb_typeof(limits) = 'object'
    AND (limits - 'max_steps' - 'max_wall_clock_seconds' - 'max_consecutive_failures' - 'approval_timeout_seconds') = '{}'::jsonb
    AND jsonb_path_exists(limits, '$ ? (@.max_steps >= 1 && @.max_steps <= 100
                                      && @.max_wall_clock_seconds >= 30 && @.max_wall_clock_seconds <= 3600
                                      && @.max_consecutive_failures >= 1 && @.max_consecutive_failures <= 10
                                      && @.approval_timeout_seconds >= 60 && @.approval_timeout_seconds <= 86400)')),
  CONSTRAINT tasks_params_scope CHECK (params IS NULL OR COALESCE(   -- COALESCE: a missing scope is NULL and must fail, not pass
    jsonb_typeof(params) = 'object'
    AND jsonb_typeof(params->'scope') = 'string'
    AND params->>'scope' IN ('customer','job','invoice')
    AND params ? 'customer'
    AND (params->>'scope' = 'customer' OR params ? 'job')
    AND (params->>'scope' <> 'invoice' OR params ? 'invoice'), false))
);

CREATE UNIQUE INDEX tasks_idem_uq ON tasks (created_by, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX tasks_pending_fifo ON tasks (target_profile, created_at, id) WHERE status = 'PENDING';
CREATE INDEX tasks_intake       ON tasks (created_at, id) WHERE status = 'PENDING' AND params IS NULL;
CREATE INDEX tasks_verifying    ON tasks (id) WHERE status = 'VERIFYING';
CREATE INDEX tasks_list         ON tasks (created_at DESC, id DESC);
CREATE INDEX tasks_status_list  ON tasks (status, created_at DESC);
CREATE INDEX tasks_partial_flag ON tasks (created_at DESC) WHERE jsonb_array_length(created_records) > 0 AND status <> 'SUCCEEDED';
CREATE INDEX tasks_review_flag  ON tasks (created_at DESC) WHERE needs_operator_review;

-- 3.4 snapshots
CREATE TABLE snapshots (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id        uuid NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
  snapshot_seq   integer NOT NULL CHECK (snapshot_seq >= 1),
  page_path      text NOT NULL,
  content        jsonb NOT NULL,
  content_sha256 char(64) NOT NULL,
  element_count  integer NOT NULL CHECK (element_count >= 0),
  truncated      boolean NOT NULL DEFAULT false,
  redaction_count integer NOT NULL DEFAULT 0,
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL DEFAULT now() + interval '30 days',
  UNIQUE (task_id, snapshot_seq)
);
CREATE INDEX snapshots_expires_idx ON snapshots (expires_at);

-- 3.5 task_steps
CREATE TABLE task_steps (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id               uuid NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
  seq                   integer NOT NULL CHECK (seq >= 1),
  action_type           text NOT NULL CHECK (action_type IN
      ('navigate','click','fill','select','wait_for','read_snapshot','request_approval','finish','unparseable')),
  action_schema_version text NOT NULL,
  proposed_action       jsonb NOT NULL,
  validation_result     validation_result NOT NULL,
  validation_errors     jsonb,
  policy_class          policy_class,
  state                 step_state NOT NULL DEFAULT 'proposed',
  resolved_target       jsonb,
  approval_payload_hash char(64) CHECK (approval_payload_hash ~ '^[0-9a-f]{64}$'),
  execution_result      jsonb,
  snapshot_id           uuid REFERENCES snapshots(id) ON DELETE SET NULL,
  snapshot_sha256       char(64),
  rationale             text CHECK (char_length(rationale) <= 300),
  created_at            timestamptz NOT NULL DEFAULT now(),
  started_at            timestamptz,
  finished_at           timestamptz,
  UNIQUE (task_id, seq),
  UNIQUE (task_id, id),
  CONSTRAINT steps_invalid_iff_state CHECK ((validation_result = 'invalid') = (state = 'invalid'))
);
CREATE INDEX task_steps_task_idx   ON task_steps (task_id, seq);
CREATE INDEX task_steps_open_idx   ON task_steps (task_id) WHERE state IN ('awaiting_approval','approved','dispatched');

-- 3.6 model_calls
CREATE TABLE model_calls (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id                 uuid NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
  step_id                 uuid,
  outcome                 text NOT NULL CHECK (outcome IN ('step','provider_error','plan_exhausted','extraction','discarded')),
  purpose                 model_call_purpose NOT NULL,
  provider                text NOT NULL CHECK (provider IN ('anthropic','openai_compatible','scripted')),
  model                   text NOT NULL,
  model_version           text,
  prompt_template_version text NOT NULL,
  temperature             numeric(3,2) NOT NULL CHECK (temperature >= 0 AND temperature <= 0.2),
  attempts                smallint NOT NULL CHECK (attempts BETWEEN 1 AND 3),
  latency_ms              integer CHECK (latency_ms >= 0),
  usage                   jsonb,
  error_class             text,
  request_sha256          char(64) NOT NULL,
  response_sha256         char(64),
  request_redacted        jsonb,
  response_redacted       jsonb,
  payloads_purged_at      timestamptz,
  created_at              timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT mc_step_for_actions CHECK (
        (purpose = 'param_extraction' AND step_id IS NULL AND outcome IN ('extraction','provider_error'))
     OR (purpose = 'next_action' AND outcome <> 'extraction' AND (step_id IS NOT NULL) = (outcome = 'step'))),
  CONSTRAINT mc_step_fk FOREIGN KEY (task_id, step_id) REFERENCES task_steps (task_id, id) ON DELETE RESTRICT
);
CREATE UNIQUE INDEX model_calls_step_uq ON model_calls (step_id) WHERE step_id IS NOT NULL;
CREATE INDEX model_calls_task_idx ON model_calls (task_id, created_at);
CREATE INDEX model_calls_purge_idx ON model_calls (created_at) WHERE payloads_purged_at IS NULL;

-- 3.6a task_records (table only; the guard trigger is in 0003)
CREATE TABLE task_records (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id       uuid NOT NULL,
  step_id       uuid NOT NULL UNIQUE,
  kind          text NOT NULL CHECK (kind IN ('customer','job','invoice')),
  record_id     text NOT NULL CHECK (record_id ~ '^[0-9]{1,18}$'),
  dispatched_at timestamptz NOT NULL,
  observed_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT task_records_step_fk FOREIGN KEY (task_id, step_id) REFERENCES task_steps (task_id, id) ON DELETE RESTRICT,
  CONSTRAINT task_records_kind_once UNIQUE (task_id, kind),
  CONSTRAINT task_records_record_uq UNIQUE (kind, record_id),
  CONSTRAINT task_records_window CHECK (observed_at >= dispatched_at)
);

-- 3.6b service_heartbeats, orchestrator_status
CREATE TABLE service_heartbeats (
  service text PRIMARY KEY CHECK (service IN ('verifier')),
  instance text NOT NULL,
  beat_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE orchestrator_status (
  id              smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  instance        text NOT NULL,
  provider        text,
  model           text,
  structured_mode text,
  key_configured  boolean NOT NULL DEFAULT false,
  problems        jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(problems) = 'array'),
  worker_ok       boolean NOT NULL DEFAULT false,
  mock_app_ok     boolean NOT NULL DEFAULT false,
  beat_at         timestamptz NOT NULL DEFAULT now()
);

-- 3.7 approvals (table and indexes; guards, notify and decision functions are in 0003)
CREATE TABLE approvals (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id             uuid NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
  step_id             uuid NOT NULL UNIQUE,
  CONSTRAINT approvals_step_fk FOREIGN KEY (task_id, step_id) REFERENCES task_steps (task_id, id) ON DELETE RESTRICT,
  kind                approval_kind NOT NULL,
  action_payload_hash char(64) NOT NULL CHECK (action_payload_hash ~ '^[0-9a-f]{64}$'),
  summary             text NOT NULL CHECK (char_length(summary) <= 1000),
  payload             jsonb NOT NULL,
  status              approval_status NOT NULL DEFAULT 'pending',
  requested_at        timestamptz NOT NULL DEFAULT now(),
  expires_at          timestamptz NOT NULL,
  decided_by          uuid REFERENCES users(id) ON DELETE RESTRICT,
  decided_at          timestamptz,
  decision_reason     text CHECK (char_length(decision_reason) <= 500),
  consumed_at         timestamptz,
  CONSTRAINT approvals_expiry_after_request CHECK (expires_at > requested_at),
  CONSTRAINT approvals_decision_consistency CHECK
     ((status IN ('approved','rejected')) = (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
  CONSTRAINT approvals_consume_only_approved CHECK (consumed_at IS NULL OR status = 'approved')
);
CREATE UNIQUE INDEX approvals_one_pending_per_task ON approvals (task_id) WHERE status = 'pending';
CREATE INDEX approvals_queue_idx ON approvals (status, requested_at DESC);
CREATE INDEX approvals_task_idx  ON approvals (task_id, requested_at);
CREATE INDEX approvals_expiry_idx ON approvals (expires_at) WHERE status = 'pending'
"""


def upgrade() -> None:
    bind = op.get_bind()
    run_script(bind, PRECHECK)
    run_script(bind, SQL)


def downgrade() -> None:
    bind = op.get_bind()
    run_script(
        bind,
        """
        DROP TABLE approvals, orchestrator_status, service_heartbeats, task_records, model_calls,
                   task_steps, snapshots, tasks, browser_profiles, sessions, login_throttle, users;
        DROP FUNCTION profile_prefixes_valid(text[]);
        DROP TYPE audit_event_type, model_call_purpose, verification_overall, approval_status, approval_kind,
                  step_state, policy_class, validation_result, actor_type, user_role, failure_reason, task_status
        """,
    )
