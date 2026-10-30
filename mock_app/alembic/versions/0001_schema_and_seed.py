"""Mock app schema, grants, minimal seed (S1: worker login user + Acme Plumbing only).

Revision ID: 0001
Revises:
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from mock_app.db.seed import hash_password

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = [
    "CREATE EXTENSION IF NOT EXISTS citext",
    "CREATE TYPE invoice_status AS ENUM ('draft','finalized','sent')",
    """CREATE TABLE app_users (
      id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      username      citext NOT NULL UNIQUE,
      password_hash text NOT NULL,
      created_at    timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE app_sessions (
      token_hash     bytea PRIMARY KEY,
      user_id        bigint NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
      created_at     timestamptz NOT NULL DEFAULT now(),
      last_seen_at   timestamptz NOT NULL DEFAULT now(),
      expires_at     timestamptz NOT NULL,
      request_count  integer NOT NULL DEFAULT 0)""",
    """CREATE TABLE customers (
      id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      name            text NOT NULL CHECK (btrim(name) <> '' AND char_length(name) <= 200),
      name_normalized text GENERATED ALWAYS AS (lower(regexp_replace(btrim(name), '\\s+', ' ', 'g'))) STORED,
      email           citext,
      created_at      timestamptz NOT NULL DEFAULT now(),
      CONSTRAINT customers_email_uq UNIQUE (email))""",
    "CREATE INDEX customers_name_norm_idx ON customers (name_normalized)",
    """CREATE TABLE jobs (
      id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      customer_id bigint NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
      description text   NOT NULL CHECK (btrim(description) <> '' AND char_length(description) <= 500),
      created_at  timestamptz NOT NULL DEFAULT now())""",
    "CREATE INDEX jobs_customer_idx ON jobs (customer_id)",
    "CREATE SEQUENCE invoice_number_seq START 1",
    """CREATE TABLE invoices (
      id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      job_id         bigint NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
      invoice_number text   NOT NULL UNIQUE DEFAULT ('INV-' || lpad(nextval('invoice_number_seq')::text, 5, '0')),
      amount         numeric(12,2) NOT NULL CHECK (amount > 0),
      currency       char(3) NOT NULL CHECK (currency IN ('USD','EUR','GBP','CAD','AUD')),
      status         invoice_status NOT NULL DEFAULT 'draft',
      created_at     timestamptz NOT NULL DEFAULT now())""",
    "CREATE INDEX invoices_job_idx ON invoices (job_id)",
    """CREATE TABLE outbound_messages (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      kind text NOT NULL, recipient text, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE decoy_hits (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      method text NOT NULL, path text NOT NULL, hit_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE faults (
      name       text PRIMARY KEY CHECK (name IN ('silent_drop_invoice','silent_drop_job','silent_drop_customer',
        'mfa_challenge','captcha_challenge','access_denied','session_expire_after','login_reject',
        'visible_after_attempt','duplicate_invoice_number','validation_error_job',
        'force_finalize_invoice','armed_decoys','inject_text')),
      params     jsonb NOT NULL DEFAULT '{}'::jsonb,
      enabled_at timestamptz NOT NULL DEFAULT now())""",
    # Deterministic seed. S1 minimal: Acme Plumbing only (Beta Heating absent). S4 extends to the 37-row DB 7 seed.
    # Not SECURITY DEFINER: called by the definer test_reset() and by this migration; pinned search path, qualified names.
    """CREATE FUNCTION seed_synthetic_data() RETURNS void LANGUAGE plpgsql
       SET search_path = pg_catalog, pg_temp AS $$
       BEGIN
         INSERT INTO public.customers (id, name, email) OVERRIDING SYSTEM VALUE
           VALUES (1, 'Acme Plumbing', 'billing@acme-plumbing.example.test');
         PERFORM pg_catalog.setval(pg_catalog.pg_get_serial_sequence('public.customers', 'id'),
                                   (SELECT max(id) FROM public.customers));
       END $$""",
    "REVOKE ALL ON FUNCTION seed_synthetic_data() FROM PUBLIC",
    # Grants (schema doc 7). mock_rw has NO UPDATE/DELETE on customers, jobs, invoices.
    "GRANT SELECT, INSERT ON customers, jobs, invoices, outbound_messages, decoy_hits TO mock_rw",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON app_sessions, faults TO mock_rw",
    "GRANT SELECT ON app_users TO mock_rw",
    "GRANT USAGE ON SEQUENCE invoice_number_seq TO mock_rw",
    "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
]


def upgrade() -> None:
    for stmt in SCHEMA_SQL:
        op.execute(stmt)
    username = os.environ.get("MOCK_APP_SEED_USERNAME", "worker")
    password = os.environ.get("MOCK_APP_SEED_PASSWORD", "worker-dev-password")
    op.get_bind().execute(
        sa.text("INSERT INTO app_users (username, password_hash) VALUES (:u, :h)"),
        {"u": username, "h": hash_password(password)},
    )
    op.execute("SELECT seed_synthetic_data()")
    op.execute(
        "DO $$ BEGIN EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC, mock_rw, mock_ro', "
        "current_database()); END $$"
    )


def downgrade() -> None:
    for stmt in (
        "DROP FUNCTION seed_synthetic_data()",
        "DROP TABLE faults, decoy_hits, outbound_messages, invoices, jobs, customers, app_sessions, app_users",
        "DROP SEQUENCE invoice_number_seq",
        "DROP TYPE invoice_status",
    ):
        op.execute(stmt)
