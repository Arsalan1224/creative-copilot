import asyncio
import logging
from collections.abc import Awaitable

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from app.worker.tasks import ping

logger = logging.getLogger(__name__)
TIMEOUT_S = 3
WORKER_TIMEOUT_S = 20


async def check_health(pool: AsyncConnectionPool, redis: Redis | None) -> dict[str, str]:
    """`redis` is None when the app uses a hosted queue instead."""
    checks = {"db": _status("db", _ping_db(pool))}
    if redis is not None:
        checks["redis"] = _status("redis", redis.ping())
    return dict(zip(checks, await asyncio.gather(*checks.values()), strict=True))


async def check_worker() -> dict[str, str]:
    """Send a task through the queue and wait for the worker's answer."""
    return {"worker": await _status("worker", _ping_worker(), WORKER_TIMEOUT_S)}


async def _ping_db(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")


async def _ping_worker() -> None:
    # Celery's client is blocking, so it runs in threads.
    task = await asyncio.to_thread(ping.delay)
    while not await asyncio.to_thread(task.ready):  # noqa: ASYNC110 (no event to wait on)
        await asyncio.sleep(0.3)
    if task.result != "pong":
        raise RuntimeError(f"unexpected answer: {task.result!r}")


async def _status(name: str, check: Awaitable, timeout_s: float = TIMEOUT_S) -> str:
    try:
        async with asyncio.timeout(timeout_s):
            await check
    except Exception:  # any failure means "down"; the cause goes to the log, not the client
        logger.exception("Health check failed: %s", name)
        return "error"
    return "ok"
