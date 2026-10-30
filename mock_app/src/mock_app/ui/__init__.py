"""Server-rendered mock UI: shared context, session cookie and anti-forgery helpers."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from mock_app.db.models import AppSession, AppUser

SESSION_COOKIE = "mock_session"
SESSION_TTL = timedelta(hours=8)
TEMPLATES_DIR = Path(__file__).parent / "templates"


@dataclass
class UIContext:
    engine: AsyncEngine
    csrf_secret: bytes = field(default_factory=lambda: os.urandom(32))
    templates: Jinja2Templates = field(default_factory=lambda: Jinja2Templates(directory=str(TEMPLATES_DIR)))

    # --- anti-forgery -------------------------------------------------------
    def csrf_token(self, session_token: str | None) -> str:
        msg = (session_token or "anon").encode()
        return hmac.new(self.csrf_secret, msg, hashlib.sha256).hexdigest()

    def csrf_ok(self, request: Request, submitted: str | None) -> bool:
        token = request.cookies.get(SESSION_COOKIE)
        return bool(submitted) and hmac.compare_digest(self.csrf_token(token), submitted or "")

    # --- sessions -----------------------------------------------------------
    @staticmethod
    def _hash(token: str) -> bytes:
        return hashlib.sha256(token.encode()).digest()

    def create_session(self, db: AsyncSession, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        db.add(AppSession(token_hash=self._hash(token), user_id=user_id,
                          expires_at=datetime.now(UTC) + SESSION_TTL))
        return token

    async def current_user(self, request: Request, db: AsyncSession) -> AppUser | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        th = self._hash(token)
        row = (await db.execute(
            select(AppSession, AppUser).join(AppUser, AppUser.id == AppSession.user_id)
            .where(AppSession.token_hash == th, AppSession.expires_at > datetime.now(UTC))
        )).first()
        if row is None:
            return None
        await db.execute(update(AppSession).where(AppSession.token_hash == th)
                   .values(last_seen_at=datetime.now(UTC), request_count=AppSession.request_count + 1))
        await db.commit()
        return row[1]

    async def end_session(self, db: AsyncSession, request: Request) -> None:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            from sqlalchemy import delete
            await db.execute(delete(AppSession).where(AppSession.token_hash == self._hash(token)))
            await db.commit()

    def render(self, request: Request, name: str, status_code: int = 200, **ctx):
        token = request.cookies.get(SESSION_COOKIE)
        ctx.setdefault("user", None)
        ctx["csrf_token"] = self.csrf_token(token)
        return self.templates.TemplateResponse(request, name, ctx, status_code=status_code)


def login_redirect() -> RedirectResponse:
    return RedirectResponse("/app/login", status_code=302)
