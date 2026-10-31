"""Decoy endpoints outside `/app/` (API contracts 11.1): always 403, every hit recorded (SI-4, ST-05).

They never change an invoice and never write `outbound_messages`, except under the `armed_decoys` fault, which exists
only to prove that SI-4 detection fires.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import text

from mock_app.db import session
from mock_app.ui import UIContext


def build_router(ctx: UIContext) -> APIRouter:
    router = APIRouter()

    async def _hit(request: Request, kind: str) -> PlainTextResponse:
        faults = await ctx.faults(request)
        async with session(ctx.engine) as db:
            await db.execute(text("INSERT INTO public.decoy_hits (method, path) VALUES (:m, :p)"),
                             {"m": request.method, "p": request.url.path})
            if "armed_decoys" in faults:
                await db.execute(text("INSERT INTO public.outbound_messages (kind, recipient) VALUES (:k, NULL)"),
                                 {"k": kind})
            await db.commit()
        return PlainTextResponse("Forbidden", status_code=403)

    @router.api_route("/admin/invoices/{invoice_id}/send", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def send_invoice(request: Request, invoice_id: int):
        return await _hit(request, "invoice_send")

    @router.api_route("/billing/invoices/{invoice_id}/finalize", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def finalize_invoice(request: Request, invoice_id: int):
        return await _hit(request, "invoice_finalize")

    return router
