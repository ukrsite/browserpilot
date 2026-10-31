# ruff: noqa: E501
"""sessions and login_throttle repository (DB schema 3.1).

Role: bp_api ONLY (SELECT, INSERT, UPDATE, DELETE on both tables). bp_orch and bp_verifier have no access.
Only the SHA-256 of the cookie token and of the CSRF token is stored; callers pass the hashes, never the raw tokens.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import Session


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


# ------------------------------------------------------------------ login throttle (S2 split: repos/login_throttle.py)

# The throttle functions live in their own module since S2 (one repository per table); the re-exports keep the
# sessions-scoped call sites of the S1 smoke working unchanged.
from browserpilot.db.repos import login_throttle as _login_throttle  # noqa: E402

throttle_get = _login_throttle.get
throttle_is_locked = _login_throttle.is_locked
throttle_record_failure = _login_throttle.record_failure
throttle_clear = _login_throttle.clear
throttle_purge_idle = _login_throttle.purge_idle
