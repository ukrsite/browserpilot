"""Mock UI service (port 8081): login, dashboard, customers, /healthz, test endpoints (non-prod only)."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from mock_app.db import make_engine, session
from mock_app.db.models import AppUser
from mock_app.db.seed import hash_password, verify_password
from mock_app.ui import SESSION_COOKIE, UIContext, customers, login_redirect

_DUMMY_HASH = hash_password("dummy-password-for-timing", iterations=200_000)
LOGIN_FAILURE_TEXT = "Invalid username or password"


@dataclass
class Settings:
    mode: str
    rw_url: str
    test_url: str | None
    test_token: str | None

    @classmethod
    def from_env(cls) -> Settings:
        mode = os.environ.get("MOCK_APP_MODE", "dev").strip().lower()
        if mode not in {"dev", "test", "prod"}:
            raise RuntimeError(f"MOCK_APP_MODE must be dev, test or prod, got {mode!r}")
        return cls(
            mode=mode,
            rw_url=os.environ["MOCK_RW_DATABASE_URL"],
            test_url=os.environ.get("MOCK_TEST_DATABASE_URL"),
            test_token=os.environ.get("MOCK_TEST_TOKEN"),
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Mock Business App", docs_url=None, redoc_url=None, openapi_url=None)
    engine = make_engine(settings.rw_url)
    ctx = UIContext(engine=engine)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/app/login", response_class=HTMLResponse)
    async def login_form(request: Request):
        return ctx.render(request, "login.html", error=None)

    @app.post("/app/login")
    async def login(request: Request, username: str = Form(""), password: str = Form(""), csrf_token: str = Form("")):
        if not ctx.csrf_ok(request, csrf_token):
            return ctx.render(request, "login.html", status_code=200, error=LOGIN_FAILURE_TEXT)
        async with session(engine) as db:
            user = await db.scalar(select(AppUser).where(AppUser.username == username.strip()))
            stored = user.password_hash if user else _DUMMY_HASH
            ok = await asyncio.to_thread(verify_password, password, stored) and user is not None
            if not ok:
                return ctx.render(request, "login.html", status_code=200, error=LOGIN_FAILURE_TEXT)
            token = ctx.create_session(db, user.id)
            await db.commit()
        resp = RedirectResponse("/app/", status_code=302)
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", path="/")
        return resp

    @app.get("/app/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        async with session(engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            return ctx.render(request, "dashboard.html", user=user)

    @app.api_route("/app/logout", methods=["GET", "POST"])
    async def logout(request: Request):
        async with session(engine) as db:
            await ctx.end_session(db, request)
        resp = RedirectResponse("/app/login", status_code=302)
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    app.include_router(customers.build_router(ctx))

    # Test endpoints exist only in test/dev mode; in prod the router is never mounted (404).
    if settings.mode in {"test", "dev"}:
        from mock_app.testing.routes import build_router as build_test_router

        app.include_router(build_test_router(settings, engine))

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("MOCK_UI_HOST", "0.0.0.0"),
                port=int(os.environ.get("MOCK_UI_PORT", "8081")))
