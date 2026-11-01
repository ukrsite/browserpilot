# ruff: noqa: E501
"""POST /api/auth/login, POST /api/auth/logout, GET /api/auth/session (API contracts 3)."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from browserpilot.api.csrf import check_origin, csrf_token_for, sha256
from browserpilot.api.deps import (
    COOKIE_NAME,
    AuthedMutation,
    Engine,
    Session,
    Settings,
    ts,
)
from browserpilot.api.errors import ApiError
from browserpilot.db import audit
from browserpilot.db.repos import sessions as sessions_repo
from browserpilot.db.repos import users as users_repo

router = APIRouter(prefix="/api/auth")

_HASHER = PasswordHasher()
# verified against when the user is unknown, so timing does not reveal existence
_DUMMY_HASH = _HASHER.hash("bp-dummy-password-not-a-real-credential")


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: Annotated[str, Field(min_length=3, max_length=64)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


def _verify(stored: str, password: str) -> bool:
    try:
        return _HASHER.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def _key_digest(username_key: str) -> str:
    return hashlib.sha256(username_key.encode()).hexdigest()[:16]


def _session_view(user_id: object, username: str, role: str, csrf: str, sess: dict) -> dict:  # type: ignore[type-arg]
    return {
        "user": {"id": str(user_id), "username": username, "role": role},
        "csrf_token": csrf,
        "session_expires_at": ts(sess["absolute_expires_at"]),
        "idle_expires_at": ts(sess["idle_expires_at"]),
    }


@router.post("/login")
async def login(
    body: LoginBody, request: Request, response: Response, settings: Settings, engine: Engine
):  # noqa: ANN201
    check_origin(request, settings.public_origin)
    username_key = body.username.strip().lower()

    async with engine.begin() as conn:
        if await sessions_repo.throttle_is_locked(conn, username_key):
            row = await sessions_repo.throttle_get(conn, username_key)
            await audit.append(
                conn,
                task_id=None,
                actor="system",
                event_type="auth.login_throttled",
                payload={"username_digest": _key_digest(username_key)},
            )
            locked_until = row["locked_until"] if row else None
            user = None
        else:
            locked_until = None
            user = await users_repo.get_by_username(conn, body.username)
    if locked_until is not None:
        raise ApiError(
            429,
            "LOGIN_THROTTLED",
            "Too many failed attempts. Try again later.",
            details={"locked_until": ts(locked_until)},
            headers={"Retry-After": str(settings.login_lock_minutes * 60)},
        )

    stored = user["password_hash"] if user else _DUMMY_HASH
    ok = await asyncio.to_thread(_verify, stored, body.password)
    ok = bool(ok and user is not None and not user["disabled"])

    if not ok:
        async with engine.begin() as conn:
            await sessions_repo.throttle_record_failure(
                conn,
                username_key,
                max_failures=settings.login_max_failures,
                lock_minutes=settings.login_lock_minutes,
            )
            await audit.append(
                conn,
                task_id=None,
                actor="system",
                event_type="auth.login_failed",
                payload={"username_digest": _key_digest(username_key)},
            )
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid username or password.")

    assert user is not None
    token = secrets.token_urlsafe(32)  # 256-bit
    csrf = csrf_token_for(token)
    previous = request.cookies.get(COOKIE_NAME)
    async with engine.begin() as conn:
        if previous and len(previous) <= 256:
            old = await sessions_repo.find_live(conn, sha256(previous))
            # contracts 3: login revokes the CALLER's previous session — a cookie belonging to some other
            # user is not the caller's, and must be left alone (st29 seeds two sessions on one client jar)
            if old is not None and old["user_id"] == user["id"]:
                await sessions_repo.revoke(conn, old["id"])
        await sessions_repo.throttle_clear(conn, username_key)
        await sessions_repo.create(
            conn,
            token_hash=sha256(token),
            csrf_hash=sha256(csrf),
            user_id=user["id"],
            role=user["role"],
            idle_minutes=settings.session_idle_minutes,
            absolute_hours=settings.session_absolute_hours,
            ip=None,
            user_agent=request.headers.get("user-agent"),
        )
        await users_repo.touch_last_login(conn, user["id"])
        live = await sessions_repo.find_live(conn, sha256(token))
        assert live is not None
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            event_type="auth.login_succeeded",
            payload={"role": user["role"]},
            actor_user_id=user["id"],
        )
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,  # starlette emits it verbatim; the cookie attr is case-insensitive (TC-S.30, contracts 2.5)
        path="/",
        max_age=settings.session_absolute_hours * 3600,
    )
    return _session_view(user["id"], str(user["username"]), user["role"], csrf, live)


@router.get("/session")
async def get_session(sess: Session):  # noqa: ANN201
    return _session_view(
        sess.user_id,
        sess.username,
        sess.role,
        csrf_token_for(sess.token),
        {
            "absolute_expires_at": sess.absolute_expires_at,
            "idle_expires_at": sess.idle_expires_at,
        },
    )


@router.post("/logout", status_code=204)
async def logout(sess: AuthedMutation, engine: Engine) -> Response:
    async with engine.begin() as conn:
        # audit first: the actor must still own a live session
        await audit.append(
            conn,
            task_id=None,
            actor="user",
            event_type="auth.logout",
            payload={},
            actor_user_id=sess.user_id,
        )
        await sessions_repo.revoke(conn, sess.id)
    resp = Response(status_code=204)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp
