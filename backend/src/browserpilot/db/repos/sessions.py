# ruff: noqa: E501
"""sessions and login_throttle repository (DB schema 3.1).

Role: bp_api ONLY (SELECT, INSERT, UPDATE, DELETE on both tables). bp_orch and bp_verifier have no access.
Only the SHA-256 of the cookie token and of the CSRF token is stored; callers pass the hashes, never the raw tokens.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import LoginThrottle, Session


def _m(row) -> dict[str, Any] | None:  # noqa: ANN001
    return None if row is None else dict(row)


async def create(
    conn: AsyncConnection,
    *,
    token_hash: bytes,
    csrf_hash: bytes,
    user_id: uuid.UUID,
    role: str,
    idle_minutes: int,
    absolute_hours: int,
    ip: str | None = None,
    user_agent: str | None = None,
) -> uuid.UUID:
    r = await conn.execute(
        sa.insert(Session)
        .values(
            token_hash=token_hash,
            csrf_hash=csrf_hash,
            user_id=user_id,
            role=role,
            idle_expires_at=sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, idle_minutes),
            absolute_expires_at=sa.func.now() + sa.func.make_interval(0, 0, 0, 0, absolute_hours),
            ip=ip,
            user_agent=(user_agent or None) and user_agent[:256],
        )
        .returning(Session.id)
    )
    return r.scalar_one()


async def find_live(conn: AsyncConnection, token_hash: bytes) -> dict[str, Any] | None:
    """The live (unrevoked, unexpired) session of an enabled user, with the user's current role."""
    r = await conn.execute(
        sa.text(
            "SELECT s.id, s.user_id, s.role AS session_role, u.role AS user_role, u.username, s.csrf_hash, "
            "       s.idle_expires_at, s.absolute_expires_at "
            "FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = :h AND s.revoked_at IS NULL AND s.idle_expires_at > now() "
            "  AND s.absolute_expires_at > now() AND NOT u.disabled"
        ),
        {"h": token_hash},
    )
    return _m(r.mappings().first())


async def touch(conn: AsyncConnection, session_id: uuid.UUID, idle_minutes: int) -> None:
    await conn.execute(
        sa.update(Session)
        .where(Session.id == session_id)
        .values(
            last_seen_at=sa.func.now(),
            idle_expires_at=sa.func.least(
                Session.absolute_expires_at,
                sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, idle_minutes),
            ),
        )
    )


async def revoke(conn: AsyncConnection, session_id: uuid.UUID) -> None:
    await conn.execute(
        sa.update(Session).where(Session.id == session_id).values(revoked_at=sa.func.now())
    )


async def revoke_all_for_user(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    await conn.execute(
        sa.update(Session)
        .where(Session.user_id == user_id, Session.revoked_at.is_(None))
        .values(revoked_at=sa.func.now())
    )


async def purge_expired(conn: AsyncConnection) -> int:
    r = await conn.execute(
        sa.delete(Session).where(
            sa.or_(
                Session.absolute_expires_at < sa.func.now(),
                Session.revoked_at < sa.func.now() - sa.text("interval '7 days'"),
            )
        )
    )
    return r.rowcount


# ------------------------------------------------------------------ login throttle (UC-1-E1, UC-1-EC1)


async def throttle_get(conn: AsyncConnection, username_key: str) -> dict[str, Any] | None:
    r = await conn.execute(
        sa.select(*LoginThrottle.__table__.columns).where(
            LoginThrottle.username_key == username_key
        )
    )
    return _m(r.mappings().first())


async def throttle_is_locked(conn: AsyncConnection, username_key: str) -> bool:
    r = await conn.execute(
        sa.select(sa.literal(1)).where(
            LoginThrottle.username_key == username_key, LoginThrottle.locked_until > sa.func.now()
        )
    )
    return r.first() is not None


async def throttle_record_failure(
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


async def throttle_clear(conn: AsyncConnection, username_key: str) -> None:
    await conn.execute(sa.delete(LoginThrottle).where(LoginThrottle.username_key == username_key))


async def throttle_purge_idle(conn: AsyncConnection) -> int:
    r = await conn.execute(
        sa.delete(LoginThrottle).where(
            LoginThrottle.updated_at < sa.func.now() - sa.text("interval '24 hours'")
        )
    )
    return r.rowcount
