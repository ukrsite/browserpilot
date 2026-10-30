# ruff: noqa: E501
"""Async engine, connection helpers and LISTEN/NOTIFY wake-up hints (DB schema 3.3, architecture 5.1).

Each process builds exactly one engine from its OWN database URL (BP_API_/BP_ORCH_/BP_VERIFIER_DATABASE_URL, or
BP_MIGRATE_DATABASE_URL for bp-admin); this module never reads the environment, so the settings classes stay
the only place a process learns its URL (C10).

Usage by role: every process (api: bp_api, orchestrator: bp_orch, verifier: bp_verifier, bp-admin: bp_owner).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine


def normalize_url(url: str) -> str:
    """Accept `postgresql://` and force the asyncpg driver."""
    u = make_url(url)
    if u.drivername in ("postgresql", "postgres"):
        u = u.set(drivername="postgresql+asyncpg")
    return u.render_as_string(hide_password=False)


def make_engine(
    url: str, *, pool_size: int = 5, max_overflow: int = 5, echo: bool = False
) -> AsyncEngine:
    return create_async_engine(
        normalize_url(url),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
        echo=echo,
    )


@contextlib.asynccontextmanager
async def transaction(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One database transaction: commit on success, roll back on any exception."""
    async with engine.begin() as conn:
        yield conn


async def current_role(conn: AsyncConnection) -> str:
    """`session_user` of the connection (startup self-check: the process is connected as the role it expects)."""
    from sqlalchemy import text

    return str((await conn.execute(text("SELECT session_user"))).scalar_one())


class Listener:
    """Dedicated, non-pooled asyncpg connection that turns NOTIFY hints into callbacks.

    Notifications are hints only (DB 3.3): every consumer also polls, and the poll is the correctness path.
    Channels: task_pending, task_verifying, task_terminal, approval_decided.
    """

    def __init__(self, url: str) -> None:
        u = make_url(normalize_url(url))
        self._dsn = u.set(drivername="postgresql").render_as_string(hide_password=False)
        self._conn: asyncpg.Connection | None = None

    async def start(self, channels: dict[str, Callable[[str], Awaitable[None] | None]]) -> None:
        self._conn = await asyncpg.connect(self._dsn)
        loop = asyncio.get_running_loop()
        for channel, cb in channels.items():

            def _cb(_c, _pid, _ch, payload, cb=cb):  # noqa: ANN001
                res = cb(payload)
                if asyncio.iscoroutine(res):
                    loop.create_task(res)

            await self._conn.add_listener(channel, _cb)

    async def stop(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
