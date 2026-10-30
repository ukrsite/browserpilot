"""Database access: async SQLAlchemy (asyncpg) engines, one per DB role."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def session(engine: AsyncEngine) -> AsyncSession:
    """Open an AsyncSession that keeps loaded attributes readable after commit."""
    return AsyncSession(engine, expire_on_commit=False)
