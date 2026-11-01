# ruff: noqa: E501
"""Route × method table for the auth / role / CSRF matrices (API contracts 12). Each entry renders a valid,
fully-attributed request; identity (cookies/CSRF) is layered on by the caller so the same table drives
every boundary test. ``anon_ok`` marks the two unauthenticated routes.
"""

from __future__ import annotations

import uuid
from typing import Any, NamedTuple


class Req(NamedTuple):
    method: str
    path: str
    body: Any
    mutating: bool


PHASH = "a" * 64


def _uuid() -> str:
    return str(uuid.uuid4())


# (method, path template, valid body, mutating). Paths with {ids} are filled with random UUIDs: routes
# that require existing rows only need to REACH the handler for these boundary tests (401/403/404 are all
# acceptable outcomes; 5xx and leaks are not).
ROUTES: list[Req] = [
    Req("GET", "/api/auth/session", None, False),
    Req("POST", "/api/auth/logout", None, True),
    Req("GET", "/api/tasks", None, False),
    Req("POST", "/api/tasks", {"instruction": "create customer Beta Heating"}, True),
    Req("GET", f"/api/tasks/{_uuid()}", None, False),
    Req("POST", f"/api/tasks/{_uuid()}/cancel", None, True),
    Req("GET", f"/api/tasks/{_uuid()}/steps", None, False),
    Req("GET", f"/api/tasks/{_uuid()}/verification", None, False),
    Req("GET", f"/api/snapshots/{_uuid()}", None, False),
    Req("GET", "/api/approvals", None, False),
    Req("GET", f"/api/approvals/{_uuid()}", None, False),
    Req(
        "POST",
        f"/api/approvals/{_uuid()}/decision",
        {"decision": "approve", "payload_hash": PHASH},
        True,
    ),
    Req("GET", "/api/audit", None, False),
    Req("GET", "/api/audit/export", None, False),
    Req("GET", "/api/providers", None, False),
    Req("GET", "/api/profiles", None, False),
]

MUTATIONS: list[Req] = [r for r in ROUTES if r.mutating]


async def fire(
    client: Any,
    req: Req,
    *,
    token: str | None = None,
    csrf: str | None = None,
    origin: str | None = None,
):
    """Issue ``req`` on ``client`` with optional session cookie, CSRF token and Origin header."""
    headers: dict[str, str] = {}
    if origin is not None:
        headers["Origin"] = origin
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    client.cookies.clear()
    if token is not None:
        client.cookies.set("bp_session", token)
    kwargs: dict[str, Any] = {"headers": headers}
    if req.body is not None:
        kwargs["json"] = req.body
    return await client.request(req.method, req.path, **kwargs)
