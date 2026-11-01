"""Network guard: origin + path-prefix allowlist on every request of a context (6.3).

Installed with ``context.route("**/*")``, so it sees top-level navigations, redirects,
subresources, XHR and form posts. Off-origin requests are aborted. Navigations and non-GET
requests must also be under an allowed path prefix. When a sensitive submit is armed, the
actual request (POST body or GET query) is canonicalised through the same hash function as the
approval and aborted unsent if it differs.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlsplit

from browserpilot.domain.allowlist import Allowlist, normalize_path
from browserpilot.domain.approval_payload import parse_form_body

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Request, Route

# Hash reported when a body cannot be canonicalised (files, exotic types, missing boundary):
# never equal to a real hash.
UNVERIFIABLE_HASH = "0" * 64


@dataclass
class ArmedSubmit:
    """A sensitive submit about to be clicked."""

    action_path: str
    method: str
    expected_hash: str
    hasher: Callable[[list[tuple[str, str]]], str]
    mismatch_hash: str | None = None
    matched: bool = False  # a request for the armed target was seen
    verified: bool = False  # ... and its hash was computed and equal to the approved one
    unarmed_write: bool = False  # a non-GET/HEAD request for anything else was aborted


@dataclass
class NetworkGuard:
    allowlist: Allowlist
    blocked: list[str] = field(default_factory=list)  # reasons only, never URLs with queries
    armed: ArmedSubmit | None = None

    def check(self, url: str, *, navigation: bool, method: str) -> str | None:
        """Return a block reason, or None when the request is allowed."""
        res = self.allowlist.check_url(url)
        if res.ok:
            return None
        if res.code == "path_not_allowed" and not navigation and method.upper() == "GET":
            return None  # same-origin subresource GET (static assets) needs only the origin
        return res.code or "blocked"

    def arm(self, armed: ArmedSubmit) -> None:
        self.armed = armed

    def disarm(self) -> ArmedSubmit | None:
        armed, self.armed = self.armed, None
        return armed

    async def install(self, context: BrowserContext) -> None:
        await context.route("**/*", self._handle)

    async def _handle(self, route: Route, request: Request) -> None:
        reason = self.check(
            request.url, navigation=request.is_navigation_request(), method=request.method
        )
        if reason is not None:
            self.blocked.append(reason)
            await route.abort("blockedbyclient")
            return
        armed = self.armed
        if armed is not None:
            if self._is_armed_target(armed, request):
                armed.matched = True
                try:
                    observed = self._observed_hash(armed, request)
                except Exception:  # noqa: BLE001 - fail closed on any canonicalisation error
                    observed = UNVERIFIABLE_HASH
                if observed != armed.expected_hash:
                    armed.mismatch_hash = observed
                    self.blocked.append("payload_mismatch")
                    await route.abort("blockedbyclient")
                    return
                armed.verified = True
            elif request.method.upper() not in ("GET", "HEAD"):
                # Fail closed: while a sensitive submit is armed, no other write may leave.
                armed.unarmed_write = True
                self.blocked.append("unarmed_write")
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    @staticmethod
    def _is_armed_target(armed: ArmedSubmit, request: Request) -> bool:
        if request.method.upper() != armed.method:
            return False
        return normalize_path(urlsplit(request.url).path or "/") == armed.action_path

    @staticmethod
    def _observed_hash(armed: ArmedSubmit, request: Request) -> str:
        if armed.method == "GET":
            pairs = parse_qsl(urlsplit(request.url).query, keep_blank_values=True)
            return armed.hasher(pairs)
        # The shared parser canonicalises urlencoded *and* multipart bodies (S4, C1: no second
        # implementation). Files with real names, exotic types and missing boundaries → fail closed.
        body = getattr(request, "post_data_buffer", None)
        if body is None:  # test stubs and drivers without the buffer: fall back to the str body
            body = (getattr(request, "post_data", None) or "").encode("utf-8", "replace")
        pairs = parse_form_body(request.headers.get("content-type") or "", body)
        if pairs is None:
            return UNVERIFIABLE_HASH
        return armed.hasher(pairs)
