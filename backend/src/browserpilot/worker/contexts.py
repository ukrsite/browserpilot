"""Per-task Playwright context lifecycle (architecture 6.1).

One Chromium process, one ``BrowserContext`` per task, created on ``POST /v1/contexts`` and
destroyed on ``DELETE``, on terminal state, and by an idle reaper that measures idle time from
the last RPC including keep-alives. No persistent user data dir, no storage state on disk.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.snapshot import RefNode
from browserpilot.domain.allowlist import Allowlist, split_origin
from browserpilot.worker.network_guard import NetworkGuard

if TYPE_CHECKING:
    from playwright.async_api import Browser, Page, Playwright

log = logging.getLogger("browserpilot.worker.contexts")

CREATE_WAIT_SECONDS = 10.0
ACTION_TIMEOUT_MS = 10_000
NAVIGATION_TIMEOUT_MS = 15_000
KEEP_ENV = frozenset({"PLAYWRIGHT_BROWSERS_PATH"})


class ContextError(Exception):
    """Lifecycle failure mapped to an HTTP status by the RPC layer."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def scrub_environment(env: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``env`` without Playwright debug, trace and logging variables (6.1)."""
    out: dict[str, str] = {}
    for key, value in env.items():
        upper = key.upper()
        if upper in ("DEBUG", "PWDEBUG") or upper.startswith(("PW_", "PLAYWRIGHT_")):
            if upper in KEEP_ENV:
                out[key] = value
            continue
        out[key] = value
    return out


def build_launch_options(
    hosts: set[str] | frozenset[str],
    *,
    headless: bool = True,
    no_sandbox: bool = False,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Chromium launch options. Pure, so a unit test can assert them (6.1)."""
    rules = ["MAP * ~NOTFOUND", *(f"EXCLUDE {h}" for h in sorted(hosts))]
    args = [f"--host-resolver-rules={', '.join(rules)}", "--disable-background-networking"]
    if no_sandbox:
        args.append("--no-sandbox")
    return {
        "headless": headless,
        "args": args,
        "env": scrub_environment(os.environ if env is None else env),
        "chromium_sandbox": not no_sandbox,
        "downloads_path": None,
        "traces_dir": None,
    }


@dataclass
class TaskContext:
    task_id: str
    profile: BrowserProfile
    allowlist: Allowlist
    guard: NetworkGuard
    browser_context: Any
    page: Page
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_activity: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    gone: asyncio.Event = field(default_factory=asyncio.Event)
    locked: bool = False
    authenticated: bool = False
    relogin_used: bool = False  # the one silent pass granted for a session-expiry landing (6.4)
    deleting: bool = False
    snapshot_seq: int = 0
    latest_seq: int = 0
    nodes: dict[str, RefNode] = field(default_factory=dict)
    last_status: int | None = None
    notes: list[str] = field(default_factory=list)

    def touch(self) -> None:
        self.last_activity = time.monotonic()


class ContextManager:
    def __init__(
        self,
        profiles: Mapping[str, BrowserProfile],
        *,
        idle_seconds: int = 900,
        headless: bool = True,
        no_sandbox: bool = False,
    ) -> None:
        self._profiles = dict(profiles)
        self._idle = idle_seconds
        self._headless = headless
        self._no_sandbox = no_sandbox
        self._contexts: dict[str, TaskContext] = {}
        self._create_lock = asyncio.Lock()
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._reaper: asyncio.Task[None] | None = None

    # ---- process lifecycle ------------------------------------------------------------------

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        # The Playwright driver inherits os.environ: scrub it before it starts.
        clean = scrub_environment(os.environ)
        for key in set(os.environ) - set(clean):
            del os.environ[key]
        hosts: set[str] = set()
        for p in self._profiles.values():
            parsed = split_origin(p.origin)
            if parsed is not None:
                hosts.add(parsed[1])
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            **build_launch_options(hosts, headless=self._headless, no_sandbox=self._no_sandbox)
        )
        self._reaper = asyncio.create_task(self._reap_loop())

    async def stop(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper
        for task_id in list(self._contexts):
            await self.delete(task_id)
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()

    # ---- context API ------------------------------------------------------------------------

    async def create(self, task_id: str, profile_id: str) -> str:
        profile = self._profiles.get(profile_id)
        if profile is None or not profile.enabled:
            raise ContextError(404, "unknown_profile", "profile is unknown or disabled")
        if self._browser is None:
            raise ContextError(503, "worker_not_ready", "browser is not running")
        deadline = time.monotonic() + CREATE_WAIT_SECONDS
        while True:
            async with self._create_lock:
                if task_id in self._contexts:
                    return task_id  # idempotent create for the same task
                busy = [
                    c
                    for c in self._contexts.values()
                    if c.profile.id == profile_id and not c.gone.is_set()
                ]
                if not busy:
                    ctx = await self._new_context(task_id, profile)
                    self._contexts[task_id] = ctx
                    return task_id
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ContextError(409, "context_busy", "a context for this profile still exists")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(busy[0].gone.wait(), timeout=remaining)

    async def _new_context(self, task_id: str, profile: BrowserProfile) -> TaskContext:
        assert self._browser is not None  # noqa: S101
        allowlist = Allowlist.build(profile.origin, profile.allowed_path_prefixes)
        bctx = await self._browser.new_context(
            service_workers="block",
            accept_downloads=False,
            viewport={"width": 1280, "height": 800},
            locale="en-US",
        )
        bctx.set_default_timeout(ACTION_TIMEOUT_MS)
        bctx.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
        guard = NetworkGuard(allowlist)
        await guard.install(bctx)
        await bctx.route_web_socket("**/*", lambda ws: asyncio.ensure_future(ws.close()))
        page = await bctx.new_page()
        ctx = TaskContext(task_id, profile, allowlist, guard, bctx, page)

        def on_page(p: Page) -> None:
            if p is not page:  # popups and new pages are closed (6.3)
                ctx.notes.append("popup closed")
                asyncio.ensure_future(p.close())

        def on_dialog(dialog: Any) -> None:
            ctx.notes.append(f"dialog dismissed ({dialog.type})")
            asyncio.ensure_future(dialog.dismiss())

        def on_response(resp: Any) -> None:
            req = resp.request
            if req.is_navigation_request() and req.frame == page.main_frame:
                ctx.last_status = resp.status

        bctx.on("page", on_page)
        page.on("dialog", on_dialog)
        page.on("response", on_response)
        return ctx

    @contextlib.asynccontextmanager
    async def use(self, task_id: str) -> AsyncIterator[TaskContext]:
        """Serialise RPCs on a context; DELETE waits behind this lock."""
        ctx = self._contexts.get(task_id)
        if ctx is None or ctx.deleting:
            raise ContextError(404, "unknown_context", "unknown context")
        async with ctx.lock:
            if ctx.deleting or self._contexts.get(task_id) is not ctx:
                raise ContextError(404, "unknown_context", "unknown context")
            ctx.touch()
            try:
                yield ctx
            finally:
                ctx.touch()

    def keepalive(self, task_id: str) -> None:
        ctx = self._contexts.get(task_id)
        if ctx is None or ctx.deleting:
            raise ContextError(404, "unknown_context", "unknown context")
        ctx.touch()

    async def delete(self, task_id: str) -> None:
        """Idempotent. Waits for any in-flight RPC; never aborts it."""
        ctx = self._contexts.get(task_id)
        if ctx is None:
            return
        ctx.deleting = True
        async with ctx.lock:
            if self._contexts.get(task_id) is ctx:
                try:
                    await ctx.browser_context.close()
                except Exception:  # noqa: BLE001 - closing a dead context must not raise
                    log.warning("context close failed", extra={"task_id": task_id})
                del self._contexts[task_id]
            ctx.gone.set()

    def list(self) -> list[TaskContext]:
        return [c for c in self._contexts.values() if not c.deleting]

    def get(self, task_id: str) -> TaskContext | None:
        return self._contexts.get(task_id)

    # ---- idle reaper ------------------------------------------------------------------------

    async def reap_once(self) -> list[str]:
        now = time.monotonic()
        stale = [
            c.task_id
            for c in self._contexts.values()
            if not c.deleting and not c.lock.locked() and now - c.last_activity > self._idle
        ]
        for task_id in stale:
            await self.delete(task_id)
        return stale

    async def _reap_loop(self) -> None:
        interval = max(1.0, min(30.0, self._idle / 4))
        while True:
            await asyncio.sleep(interval)
            try:
                await self.reap_once()
            except Exception:  # noqa: BLE001 - the reaper must keep running
                log.exception("idle reaper iteration failed")
