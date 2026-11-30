import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.config import get_settings
from app.resources.health.views import router as health_router
from app.utils.db.postgres import get_engine
from app.utils.db.psycopg_pool import create_pool
from app.utils.langfuse_client import get_langfuse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    langfuse = get_langfuse()
    settings = get_settings()
    app.state.redis = Redis.from_url(settings.redis_url) if settings.uses_redis else None
    app.state.pool = create_pool()
    # Don't block startup on the database; /health reports it if it is down.
    await app.state.pool.open(wait=False)
    yield
    await app.state.pool.close()
    if app.state.redis:
        await app.state.redis.aclose()
    await get_engine().dispose()
    if langfuse:
        langfuse.shutdown()


def create_app() -> FastAPI:
    app = FastAPI(title="Creative Copilot API", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    return app


app = create_app()
