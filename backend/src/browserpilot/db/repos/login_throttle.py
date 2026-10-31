# ruff: noqa: E501
"""login_throttle repository (DB schema 3.1, UC-1-E1 / UC-1-EC1).

Role: bp_api ONLY. Keyed by the lower-cased submitted name whether or not the user exists, so probing does not
leak account existence through timing differences in the users lookup. An unexpired ``locked_until`` protects a
row from the idle purge (TC-D.23) - removing the row would silently unlock the account.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import LoginThrottle


async def get(conn: AsyncConnection, username_key: str) -> dict[str, Any] | None:
    r = await conn.execute(
        sa.select(*LoginThrottle.__table__.columns).where(LoginThrottle.username_key == username_key)
    )
    row = r.mappings().first()
    return dict(row) if row is not None else None


async def is_locked(conn: AsyncConnection, username_key: str) -> bool:
    r = await conn.execute(
        sa.select(sa.literal(1)).where(
            LoginThrottle.username_key == username_key, LoginThrottle.locked_until > sa.func.now()
        )
    )
    return r.first() is not None


async def record_failure(
    conn: AsyncConnection, username_key: str, *, max_failures: int, lock_minutes: int
) -> datetime | None:
    """Count one failure (keyed by the submitted name whether or not it exists); lock at max_failures. Returns locked_until."""
    r = await conn.execute(
        sa.text(
            "INSERT INTO login_throttle (username_key, failed_count, updated_at) VALUES (:k, 1, now()) "
            "ON CONFLICT (username_key) DO UPDATE SET failed_count = login_throttle.failed_count + 1, updated_at = now(), "
            "  locked_until = CASE WHEN login_throttle.failed_count + 1 >= :mx "
            "                      THEN now() + make_interval(mins => :lock) ELSE login_throttle.locked_until END "
            "RETURNING locked_until"
        ),
        {"k": username_key, "mx": max_failures, "lock": lock_minutes},
    )
    return r.scalar_one()


async def clear(conn: AsyncConnection, username_key: str) -> None:
    await conn.execute(sa.delete(LoginThrottle).where(LoginThrottle.username_key == username_key))


async def purge_idle(conn: AsyncConnection) -> int:
    # an unexpired lock is never purged, however idle the row is: dropping it would silently unlock the account
    r = await conn.execute(
        sa.delete(LoginThrottle).where(
            LoginThrottle.updated_at < sa.func.now() - sa.text("interval '24 hours'"),
            sa.or_(LoginThrottle.locked_until.is_(None), LoginThrottle.locked_until < sa.func.now()),
        )
    )
    return r.rowcount
