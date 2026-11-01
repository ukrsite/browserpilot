# ruff: noqa: E501
"""FastAPI dependencies: settings, engine, session authentication, CSRF and role checks."""

from __future__ import annotations

import base64
import binascii
import json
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


def parse_ts(value: str) -> datetime:
    """Inverse of :func:`ts` (also accepts other RFC 3339 forms); raises ValueError on garbage."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def encode_cursor(payload: Any) -> str:
    """base64url(JSON) keyset marker (API 3.5), no padding."""
    raw = json.dumps(payload, separators=(",", ":"), default=str).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(value: str, path: str = "cursor") -> Any:
    try:
        return json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "The request is invalid.",
            details={
                "fields": [
                    {"path": path, "code": "invalid_cursor", "message": "cursor is not a valid page marker"}
                ]
            },
        ) from exc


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


_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def route_template(request: Request) -> str:
    """``"POST /api/tasks/{task_id}/cancel"`` — the routed path TEMPLATE, so an audit payload can never
    carry a resource uuid (route resolution already happened when dependencies run)."""
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    return f"{request.method} {path}"


async def _audit_anonymous_denied(request: Request, engine: AsyncEngine) -> None:
    """PRD FR-62: a refused WRITE attempt with no valid session is still audited, with NULL actor_user_id."""
    if request.method not in _MUTATING_METHODS:
        return
    async with engine.begin() as conn:
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            event_type="access.denied",
            payload={"route": route_template(request), "role": None},
            actor_user_id=None,
        )


async def require_session(request: Request, settings: Settings, engine: Engine) -> SessionInfo:
    token = request.cookies.get(COOKIE_NAME)
    row: dict[str, Any] | None = None
    if token and len(token) <= 256:
        async with engine.begin() as conn:
            row = await sessions_repo.find_live(conn, sha256(token))
            if row is not None:
                await sessions_repo.touch(conn, row["id"], settings.session_idle_minutes)
    if row is None:
        await _audit_anonymous_denied(request, engine)
        raise ApiError(401, "UNAUTHENTICATED", "Authentication required.")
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


async def audit_denied(engine: AsyncEngine, sess: SessionInfo, route: str) -> None:
    """access.denied in its own transaction (the request itself fails). ``route`` is a route TEMPLATE —
    a resolved path could leak resource uuids into the audit trail."""
    async with engine.begin() as conn:
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            event_type="access.denied",
            payload={"route": route, "role": sess.role},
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
        await audit_denied(engine, sess, route_template(request))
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
