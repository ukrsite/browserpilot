# ruff: noqa: E501
"""Alembic environment: online, async (asyncpg), run as the schema owner role bp_owner.

The URL comes only from BP_MIGRATE_DATABASE_URL (architecture 13.1); it is never written to
alembic.ini. Services never run DDL: this file is used by the `migrate` compose service and by
`bp-admin` only.
"""

from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig

from alembic import context
from browserpilot.db.models import Base
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("BP_MIGRATE_DATABASE_URL", "").strip()
    if not url:
        sys.exit("alembic: BP_MIGRATE_DATABASE_URL is not set (role bp_owner is required)")
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def _do_run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit(
        "offline migrations are not supported: they need role checks against a live server"
    )
asyncio.run(_run_async())
