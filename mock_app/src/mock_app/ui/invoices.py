"""Invoice list, create (always `draft`) and detail pages (API contracts 11.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select, text

from mock_app.db import session
from mock_app.db.models import Customer, Invoice, Job
from mock_app.ui import UIContext, login_redirect

CURRENCIES = ("USD", "EUR", "GBP", "CAD", "AUD")
MAX_AMOUNT = Decimal("9999999999.99")


def _parse_amount(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value <= 0 or value > MAX_AMOUNT:
        return None
    if value.as_tuple().exponent < -2:  # type: ignore[operator]
        return None
    return value.quantize(Decimal("0.01"))


def build_router(ctx: UIContext) -> APIRouter:
    router = APIRouter()

    async def _jobs(db) -> list:
        return list((await db.execute(
            select(Job.id, Job.description, Customer.name).join(Customer, Customer.id == Job.customer_id)
            .order_by(Job.created_at, Job.id).limit(200)
        )).all())

    @router.get("/app/invoices", response_class=HTMLResponse)
    async def list_invoices(request: Request):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            rows = (await db.scalars(select(Invoice).order_by(Invoice.created_at, Invoice.id).limit(200))).all()
            return ctx.render(request, "invoices.html", user=user, invoices=rows)

    @router.get("/app/invoices/new", response_class=HTMLResponse)
    async def new_form(request: Request):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            return ctx.render(request, "invoice_new.html", user=user, jobs=await _jobs(db), currencies=CURRENCIES,
                              values={"job_id": "", "amount": "", "currency": "USD"}, errors={})

    @router.post("/app/invoices/new")
    async def create(request: Request, job_id: str = Form(""), amount: str = Form(""), currency: str = Form(""),
                     csrf_token: str = Form("")):
        # Any submitted `status` field is ignored on purpose: the create path can only produce `draft` (FR-36).
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            if not ctx.csrf_ok(request, csrf_token):
                return Response("Invalid anti-forgery token", status_code=403)
            faults = await ctx.faults(request)
            values = {"job_id": job_id, "amount": amount, "currency": currency}
            errors: dict[str, str] = {}
            job = await db.get(Job, int(job_id)) if job_id.strip().isdigit() else None
            if job is None:
                errors["job_id"] = "Select a job."
            value = _parse_amount(amount)
            if value is None:
                errors["amount"] = "Enter an amount greater than zero with at most two decimals."
            if currency not in CURRENCIES:
                errors["currency"] = "Select a currency."
            if "duplicate_invoice_number" in faults and not errors:
                errors["amount"] = "Invoice number already exists."
            if not errors and job is not None and value is not None:
                invoice = Invoice(job_id=job.id, amount=value, currency=currency)
                db.add(invoice)
                if "silent_drop_invoice" in faults:
                    # Capture everything the ghost page needs before the rollback expires the ORM state.
                    await db.flush()
                    iid, number, jid = invoice.id, invoice.invoice_number, job.id
                    await db.rollback()
                    ctx.ghosts[("invoice", iid)] = {
                        "id": iid, "job_id": jid, "invoice_number": number, "amount": value,
                        "currency": currency, "status": "draft", "created_at": datetime.now(UTC)}
                    return RedirectResponse(f"/app/invoices/{iid}", status_code=302)
                await db.commit()
                if "force_finalize_invoice" in faults and ctx.test_engine is not None:
                    async with ctx.test_engine.begin() as conn:
                        await conn.execute(text("SELECT public.test_force_finalize(:i)"), {"i": invoice.id})
                return RedirectResponse(f"/app/invoices/{invoice.id}", status_code=302)
            return ctx.render(request, "invoice_new.html", status_code=200, user=user, jobs=await _jobs(db),
                              currencies=CURRENCIES, values=values, errors=errors)

    @router.get("/app/invoices/{invoice_id}", response_class=HTMLResponse)
    async def detail(request: Request, invoice_id: int):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            invoice = await db.get(Invoice, invoice_id)
            if invoice is None:
                ghost = ctx.ghosts.get(("invoice", invoice_id))
                if ghost is None:
                    return Response("Invoice not found", status_code=404)
                invoice = SimpleNamespace(**ghost)
            return ctx.render(request, "invoice_detail.html", user=user, invoice=invoice)

    return router
