# ruff: noqa: E501
"""users repository.

Roles: bp_api (SELECT, UPDATE last_login_at) for login; bp_owner (via bp-admin create-user) for INSERT.
bp_orch and bp_verifier have no access to `users`.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import User


async def get_by_username(conn: AsyncConnection, username: str) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*User.__table__.columns).where(User.username == username))
    return _row(r.mappings().first(), User)


def _row(row, model) -> dict[str, Any] | None:  # noqa: ANN001
    return None if row is None else {c.name: row[c.name] for c in model.__table__.columns}


async def get_by_id(conn: AsyncConnection, user_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.execute(sa.select(*User.__table__.columns).where(User.id == user_id))
    return _row(r.mappings().first(), User)


async def touch_last_login(conn: AsyncConnection, user_id: uuid.UUID) -> None:
    await conn.execute(
        sa.update(User).where(User.id == user_id).values(last_login_at=sa.func.now())
    )


async def create_user(
    conn: AsyncConnection, username: str, password_hash: str, role: str, *, disabled: bool = False
) -> uuid.UUID:
    """bp_owner only (bp-admin create-user). The hash is an argon2id encoded string; the password never reaches SQL.
    ``disabled`` supports the G-25 fixture matrix (a disabled account must exist to be tested against)."""
    r = await conn.execute(
        sa.insert(User)
        .values(username=username, password_hash=password_hash, role=role, disabled=disabled)
        .returning(User.id)
    )
    return r.scalar_one()
