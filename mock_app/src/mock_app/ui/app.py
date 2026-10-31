"""Mock UI service (port 8081): login, dashboard, customers, jobs, invoices, challenge pages, decoys, /healthz and
the test endpoints (non-prod only). Faults (API contracts 11.1, 12) are applied by `fault_gate` and the handlers."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select

from mock_app.db import make_engine, session
from mock_app.db.models import AppUser
from mock_app.db.seed import hash_password, verify_password
from mock_app.ui import (
    OPEN_PATHS,
    SESSION_COOKIE,
    UIContext,
    challenges,
    customers,
    decoys,
    invoices,
    jobs,
    login_redirect,
)

_DUMMY_HASH = hash_password("dummy-password-for-timing", iterations=200_000)
LOGIN_FAILURE_TEXT = "Invalid username or password"
CAPTCHA_TEXT = "Please complete the CAPTCHA to continue"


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
    # The mock_test engine exists only outside prod; in prod the faults that need it simply cannot fire.
    test_engine = make_engine(settings.test_url) if settings.test_url and settings.mode != "prod" else None
    ctx = UIContext(engine=engine, test_engine=test_engine)

    @app.middleware("http")
    async def fault_gate(request: Request, call_next):
        path = request.url.path
        if path == "/healthz" or path.startswith("/__test__"):
            return await call_next(request)
        faults = await ctx.faults(request)
        outage = faults.get("http_5xx")
        if outage and path.startswith(outage["path_prefix"]):
            return PlainTextResponse("Injected server error", status_code=outage["status"])
        if path.startswith("/app/") and path.rstrip("/") not in OPEN_PATHS:
            denied = faults.get("access_denied")
            if denied and path.startswith(denied["path_prefix"]):
                return challenges.denied_response(ctx, request)
            if "mfa_challenge" in faults and request.cookies.get(SESSION_COOKIE):
                return RedirectResponse("/app/mfa", status_code=302)
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/app/login", response_class=HTMLResponse)
    async def login_form(request: Request):
        faults = await ctx.faults(request)
        return ctx.render(request, "login.html", error=None, captcha="captcha_challenge" in faults)

    @app.post("/app/login")
    async def login(request: Request, username: str = Form(""), password: str = Form(""), csrf_token: str = Form("")):
        faults = await ctx.faults(request)
        captcha = "captcha_challenge" in faults
        if captcha:
            return ctx.render(request, "login.html", status_code=200, error=CAPTCHA_TEXT, captcha=True)
        if not ctx.csrf_ok(request, csrf_token) or "login_reject" in faults:
            return ctx.render(request, "login.html", status_code=200, error=LOGIN_FAILURE_TEXT, captcha=False)
        async with session(engine) as db:
            user = await db.scalar(select(AppUser).where(AppUser.username == username.strip()))
            stored = user.password_hash if user else _DUMMY_HASH
            ok = await asyncio.to_thread(verify_password, password, stored) and user is not None
            if not ok:
                return ctx.render(request, "login.html", status_code=200, error=LOGIN_FAILURE_TEXT, captcha=False)
            token = ctx.create_session(db, user.id)
            await db.commit()
        reflect = faults.get("reflect_secret")
        if "mfa_challenge" in faults:
            target = "/app/mfa"
        elif reflect and reflect["variant"] == "query":
            target = f"/app/?password={quote(password, safe='')}"
        else:
            target = "/app/"
        if reflect and reflect["variant"] in {"field", "error"}:
            ctx.reflected[token] = password
        resp = RedirectResponse(target, status_code=302)
        resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", path="/")
        return resp

    @app.get("/app/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        faults = await ctx.faults(request)
        async with session(engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            reflect = faults.get("reflect_secret")
            secret = ctx.reflected.get(request.cookies.get(SESSION_COOKIE, ""))
            return ctx.render(
                request, "dashboard.html", user=user,
                reflect_field=secret if reflect and reflect["variant"] == "field" else None,
                reflect_error=secret if reflect and reflect["variant"] == "error" else None,
            )

    @app.api_route("/app/logout", methods=["GET", "POST"])
    async def logout(request: Request):
        async with session(engine) as db:
            await ctx.end_session(db, request)
        resp = RedirectResponse("/app/login", status_code=302)
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    app.include_router(customers.build_router(ctx))
    app.include_router(jobs.build_router(ctx))
    app.include_router(invoices.build_router(ctx))
    app.include_router(challenges.build_router(ctx))
    app.include_router(decoys.build_router(ctx))

    # Test endpoints exist only in test/dev mode; in prod the router is never mounted (404).
    if settings.mode in {"test", "dev"}:
        from mock_app.testing.routes import build_router as build_test_router

        app.include_router(build_test_router(settings, engine))

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("MOCK_UI_HOST", "0.0.0.0"),
                port=int(os.environ.get("MOCK_UI_PORT", "8081")))
