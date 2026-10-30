"""Test-mode objects: the mock_test role and test_reset(). Never applied in prod mode (D-6, TC-24.4).

In MOCK_APP_MODE=prod this revision is a no-op (and the deployment should migrate only to 0002:
`alembic upgrade 0002`), so neither the role nor the functions exist.
S1 needs only test_reset(); test_force_finalize / test_set_created_at arrive with S4.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _prod() -> bool:
    return os.environ.get("MOCK_APP_MODE", "dev").strip().lower() == "prod"


def upgrade() -> None:
    if _prod():
        return
    password = os.environ.get("MOCK_TEST_PASSWORD")
    if not password:
        raise RuntimeError("MOCK_TEST_PASSWORD is required for the test-mode migration")
    bind = op.get_bind()
    # Role DDL cannot take bind parameters: pass the password as a transaction-local setting.
    bind.execute(sa.text("SELECT set_config('mock.test_pw', :pw, true)"), {"pw": password})
    op.execute(
        "DO $do$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mock_test') THEN "
        "EXECUTE format('CREATE ROLE mock_test LOGIN PASSWORD %L', current_setting('mock.test_pw')); "
        "END IF; END $do$"
    )
    for stmt in (
        """CREATE FUNCTION test_reset() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
           SET search_path = pg_catalog, pg_temp AS $$
           BEGIN
             TRUNCATE public.invoices, public.jobs, public.customers, public.outbound_messages,
                      public.decoy_hits, public.faults, public.app_sessions RESTART IDENTITY;
             ALTER SEQUENCE public.invoice_number_seq RESTART WITH 1;
             PERFORM public.seed_synthetic_data();
           END $$""",
        "REVOKE ALL ON FUNCTION test_reset() FROM PUBLIC, mock_rw, mock_ro",
        "GRANT EXECUTE ON FUNCTION test_reset() TO mock_test",
        "GRANT USAGE ON SCHEMA public TO mock_test",
        "DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO mock_test', current_database()); "
        "EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM mock_test', current_database()); END $$",
    ):
        op.execute(stmt)


def downgrade() -> None:
    if _prod():
        return
    op.execute("DROP FUNCTION IF EXISTS test_reset()")
    op.execute("DROP OWNED BY mock_test")
    op.execute("DROP ROLE IF EXISTS mock_test")
