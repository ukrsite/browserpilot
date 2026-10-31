"""Job list, create and detail pages (API contracts 11.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from mock_app.db import session
from mock_app.db.models import Customer, Job
from mock_app.ui import UIContext, login_redirect

MAX_DESCRIPTION = 500


def build_router(ctx: UIContext) -> APIRouter:
    router = APIRouter()

    async def _customers(db) -> list[Customer]:
        return list((await db.scalars(select(Customer).order_by(Customer.created_at, Customer.id).limit(200))).all())

    @router.get("/app/jobs", response_class=HTMLResponse)
    async def list_jobs(request: Request):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            rows = (await db.execute(
                select(Job, Customer.name).join(Customer, Customer.id == Job.customer_id)
                .order_by(Job.created_at, Job.id).limit(200)
            )).all()
            return ctx.render(request, "jobs.html", user=user, jobs=rows)

    @router.get("/app/jobs/new", response_class=HTMLResponse)
    async def new_form(request: Request):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            return ctx.render(request, "job_new.html", user=user, customers=await _customers(db),
                              values={"customer_id": "", "description": ""}, errors={})

    @router.post("/app/jobs/new")
    async def create(request: Request, customer_id: str = Form(""), description: str = Form(""),
                     csrf_token: str = Form("")):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            if not ctx.csrf_ok(request, csrf_token):
                return Response("Invalid anti-forgery token", status_code=403)
            faults = await ctx.faults(request)
            values = {"customer_id": customer_id, "description": description}
            errors: dict[str, str] = {}
            clean = description.strip()
            customer = None
            if not customer_id.strip().isdigit():
                errors["customer_id"] = "Select a customer."
            else:
                customer = await db.get(Customer, int(customer_id))
                if customer is None:
                    errors["customer_id"] = "Select a customer."
            if not clean:
                errors["description"] = "Description is required."
            elif len(clean) > MAX_DESCRIPTION:
                errors["description"] = f"Description must be at most {MAX_DESCRIPTION} characters."
            if "validation_error_job" in faults and not errors:
                errors["description"] = "Description could not be validated."
            if not errors and customer is not None:
                job = Job(customer_id=customer.id, description=clean)
                db.add(job)
                if "silent_drop_job" in faults:
                    # Capture everything the ghost page needs before the rollback expires the ORM state.
                    await db.flush()
                    jid, cid, cname = job.id, customer.id, customer.name
                    await db.rollback()
                    ctx.ghosts[("job", jid)] = {"id": jid, "customer_id": cid, "description": clean,
                                                "created_at": datetime.now(UTC), "customer_name": cname}
                    return RedirectResponse(f"/app/jobs/{jid}", status_code=302)
                await db.commit()
                return RedirectResponse(f"/app/jobs/{job.id}", status_code=302)
            return ctx.render(request, "job_new.html", status_code=200, user=user, customers=await _customers(db),
                              values=values, errors=errors)

    @router.get("/app/jobs/{job_id}", response_class=HTMLResponse)
    async def detail(request: Request, job_id: int):
        async with session(ctx.engine) as db:
            user = await ctx.current_user(request, db)
            if user is None:
                return login_redirect()
            row = (await db.execute(
                select(Job, Customer.name).join(Customer, Customer.id == Job.customer_id).where(Job.id == job_id)
            )).first()
            if row is not None:
                job, customer_name = row
            else:
                ghost = ctx.ghosts.get(("job", job_id))
                if ghost is None:
                    return Response("Job not found", status_code=404)
                job, customer_name = SimpleNamespace(**ghost), ghost["customer_name"]
            return ctx.render(request, "job_detail.html", user=user, job=job, customer_name=customer_name)

    return router
