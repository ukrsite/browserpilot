"""Read-only verification views for mock_ro (SI-8): mock_ro has no access to public tables.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for stmt in (
        "CREATE SCHEMA verify",
        "CREATE VIEW verify.customers AS SELECT id, name, name_normalized, email, created_at FROM public.customers",
        "CREATE VIEW verify.jobs AS SELECT id, customer_id, description, created_at FROM public.jobs",
        "CREATE VIEW verify.invoices AS SELECT id, job_id, invoice_number, amount, currency, status, created_at "
        "FROM public.invoices",
        "CREATE VIEW verify.faults AS SELECT name, params FROM public.faults WHERE name = 'visible_after_attempt'",
        "REVOKE ALL ON SCHEMA public FROM mock_ro",
        "GRANT USAGE ON SCHEMA verify TO mock_ro",
        # views run with owner rights; mock_ro has no table access
        "GRANT SELECT ON ALL TABLES IN SCHEMA verify TO mock_ro",
    ):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP SCHEMA verify CASCADE")
