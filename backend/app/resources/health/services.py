import asyncio
import logging
from collections.abc import Awaitable

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

logger = logging.getLogger(__name__)
TIMEOUT_S = 3


async def check_health(pool: AsyncConnectionPool, redis: Redis) -> dict[str, str]:
    db, cache = await asyncio.gather(_status("db", _ping_db(pool)), _status("redis", redis.ping()))
    return {"db": db, "redis": cache}


async def _ping_db(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")


async def _status(name: str, check: Awaitable) -> str:
    try:
        async with asyncio.timeout(TIMEOUT_S):
            await check
    except Exception:  # any failure means "down"; the cause goes to the log, not the client
        logger.exception("Health check failed: %s", name)
        return "error"
    return "ok"
