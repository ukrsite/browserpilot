"""Customer list/search, create and detail pages."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from mock_app.db import session
from mock_app.db.models import Customer
from mock_app.ui import UIContext, login_redirect

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _int(value: str | None, default: int, lo: int, hi: int | None = None) -> int:
    try:
        n = int(value) if value is not None else default
    except ValueError:
        n = default
    n = max(lo, n)
    return min(n, hi) if hi is not None else n


def normalize(text: str) -> str:
    return " ".join(text.split()).lower()


def build_router(ctx: UIContext) -> APIRouter:
    router = APIRouter()

    @router.get("/app/customers", response_class=HTMLResponse)
    async def list_customers(request: Request, q: str = "", page: str | None = None, page_size: str | None = None):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            size = _int(page_size, DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
            where = []
            needle = normalize(q)
            if needle:
                escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                where.append(Customer.name_normalized.like(f"%{escaped}%", escape="\\"))
            total = await db.scalar(select(func.count()).select_from(Customer).where(*where)) or 0
            pages = max(1, math.ceil(total / size))
            pg = _int(page, 1, 1)
            rows = (await db.scalars(
                select(Customer).where(*where)
                .order_by(Customer.created_at, Customer.id).limit(size).offset((pg - 1) * size)
            )).all()
            return ctx.render(request, "customers.html", user=user, customers=rows, q=q,
                              total=total, page=pg, pages=pages, page_size=size)

    @router.get("/app/customers/new", response_class=HTMLResponse)
    async def new_form(request: Request):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            return ctx.render(request, "customer_new.html", user=user, values={"name": "", "email": ""}, errors={})

    @router.post("/app/customers/new")
    async def create(request: Request, name: str = Form(""), email: str = Form(""), csrf_token: str = Form("")):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            if not ctx.csrf_ok(request, csrf_token):
                return Response("Invalid anti-forgery token", status_code=403)
            values = {"name": name, "email": email}
            errors: dict[str, str] = {}
            clean_name = name.strip()
            clean_email = email.strip() or None
            if not clean_name:
                errors["name"] = "Name is required."
            elif len(clean_name) > 200:
                errors["name"] = "Name must be at most 200 characters."
            if clean_email and not _EMAIL_RE.match(clean_email):
                errors["email"] = "Enter a valid email address."
            if not errors:
                try:
                    cust = Customer(name=clean_name, email=clean_email)
                    db.add(cust)
                    if "silent_drop_customer" in await ctx.faults(request):
                        # Fault: identical success redirect and page, nothing persisted (the id is consumed).
                        await db.flush()
                        cid = cust.id
                        await db.rollback()
                        ctx.ghosts[("customer", cid)] = {
                            "id": cid, "name": clean_name, "email": clean_email, "created_at": datetime.now(UTC)}
                        return RedirectResponse(f"/app/customers/{cid}", status_code=302)
                    await db.commit()
                    return RedirectResponse(f"/app/customers/{cust.id}", status_code=302)
                except IntegrityError:
                    await db.rollback()
                    errors["email"] = "A customer with this email already exists."
            return ctx.render(request, "customer_new.html", status_code=200, user=user, values=values, errors=errors)

    @router.get("/app/customers/{customer_id}", response_class=HTMLResponse)
    async def detail(request: Request, customer_id: int):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            cust = await db.get(Customer, customer_id)
            if cust is None:
                ghost = ctx.ghosts.get(("customer", customer_id))
                if ghost is None:
                    return Response("Customer not found", status_code=404)
                cust = SimpleNamespace(**ghost)
            return ctx.render(request, "customer_detail.html", user=user, customer=cust)

    return router
