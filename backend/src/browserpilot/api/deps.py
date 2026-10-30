# ruff: noqa: E501
"""FastAPI dependencies: settings, engine, session authentication, CSRF and role checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.api.csrf import check_csrf, sha256
from browserpilot.api.errors import ApiError
from browserpilot.api.settings import ApiSettings
from browserpilot.db import audit
from browserpilot.db.repos import sessions as sessions_repo

COOKIE_NAME = "bp_session"


def ts(value: datetime | None) -> str | None:
    """RFC 3339 UTC with microseconds."""
    if value is None:
        return None
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def get_settings(request: Request) -> ApiSettings:
    s: ApiSettings = request.app.state.settings
    return s


def get_engine(request: Request) -> AsyncEngine:
    e: AsyncEngine = request.app.state.engine
    return e


Settings = Annotated[ApiSettings, Depends(get_settings)]
Engine = Annotated[AsyncEngine, Depends(get_engine)]


@dataclass(frozen=True)
class SessionInfo:
    id: uuid.UUID
    user_id: uuid.UUID
    username: str
    role: str  # users.role (current)
    session_role: str
    token: str
    csrf_hash: bytes
    idle_expires_at: datetime
    absolute_expires_at: datetime

    @property
    def token_hash(self) -> bytes:
        return sha256(self.token)


async def require_session(request: Request, settings: Settings, engine: Engine) -> SessionInfo:
    token = request.cookies.get(COOKIE_NAME)
    if not token or len(token) > 256:
        raise ApiError(401, "UNAUTHENTICATED", "Authentication required.")
    async with engine.begin() as conn:
        row: dict[str, Any] | None = await sessions_repo.find_live(conn, sha256(token))
        if row is None:
            raise ApiError(401, "UNAUTHENTICATED", "Authentication required.")
        await sessions_repo.touch(conn, row["id"], settings.session_idle_minutes)
    return SessionInfo(
        id=row["id"],
        user_id=row["user_id"],
        username=str(row["username"]),
        role=row["user_role"],
        session_role=row["session_role"],
        token=token,
        csrf_hash=bytes(row["csrf_hash"]),
        idle_expires_at=row["idle_expires_at"],
        absolute_expires_at=row["absolute_expires_at"],
    )


async def audit_denied(engine: AsyncEngine, sess: SessionInfo, what: str) -> None:
    """access.denied in its own transaction (the request itself fails)."""
    async with engine.begin() as conn:
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            event_type="access.denied",
            payload={"attempted": what, "role": sess.role},
            actor_user_id=sess.user_id,
        )


async def require_operator_mutation(
    request: Request,
    settings: Settings,
    engine: Engine,
    sess: Annotated[SessionInfo, Depends(require_session)],
) -> SessionInfo:
    """Session (401) -> Origin + CSRF (403 CSRF_FAILED) -> operator role (403 FORBIDDEN + access.denied)."""
    check_csrf(request, settings.public_origin, sess.csrf_hash)
    if sess.role != "operator" or sess.session_role != "operator":
        await audit_denied(engine, sess, f"{request.method} {request.url.path}")
        raise ApiError(403, "FORBIDDEN", "Your role may not perform this action.")
    return sess


async def require_authed_mutation(
    request: Request, settings: Settings, sess: Annotated[SessionInfo, Depends(require_session)]
) -> SessionInfo:
    """Session + Origin + CSRF, any role (logout)."""
    check_csrf(request, settings.public_origin, sess.csrf_hash)
    return sess


Session = Annotated[SessionInfo, Depends(require_session)]
OperatorMutation = Annotated[SessionInfo, Depends(require_operator_mutation)]
AuthedMutation = Annotated[SessionInfo, Depends(require_authed_mutation)]
