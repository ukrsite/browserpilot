"""Challenge and denial pages for fault injection: MFA, CAPTCHA and access denied (API contracts 11.1).

The worker detects these deterministically (URL path and fixed text); the challenges can never be solved.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, Response

from mock_app.ui import UIContext


def denied_response(ctx: UIContext, request: Request) -> Response:
    return ctx.render(request, "denied.html", status_code=403)


def build_router(ctx: UIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/app/mfa", response_class=HTMLResponse)
    async def mfa(request: Request):
        return ctx.render(request, "mfa.html", error=None)

    @router.post("/app/mfa", response_class=HTMLResponse)
    async def mfa_submit(request: Request, otp: str = Form("")):
        return ctx.render(request, "mfa.html", error="Invalid verification code")

    @router.get("/app/captcha", response_class=HTMLResponse)
    async def captcha(request: Request):
        return ctx.render(request, "captcha.html")

    @router.get("/app/denied", response_class=HTMLResponse)
    async def denied(request: Request):
        return denied_response(ctx, request)

    return router
