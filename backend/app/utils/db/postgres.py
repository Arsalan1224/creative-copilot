"""SQLAlchemy engines and sessions, used by the app's own tables."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    """For the API."""
    return create_async_engine(get_settings().sqlalchemy_url, pool_pre_ping=True, pool_size=5)


@lru_cache
def get_lock_engine() -> AsyncEngine:
    """For locks that last a whole turn. Outside the pool, or enough turns at once would leave no
    connection for the work they wait for.
    """
    return create_async_engine(get_settings().sqlalchemy_url, poolclass=NullPool)


@lru_cache
def get_sync_engine() -> Engine:
    """For background jobs, which are not async."""
    return create_engine(get_settings().sqlalchemy_url, pool_pre_ping=True, pool_size=2)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        yield session
