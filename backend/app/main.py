import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.config import get_settings
from app.resources.chat.views import chat_router
from app.resources.chat.views import router as chats_router
from app.resources.health.views import router as health_router
from app.resources.health.views import worker_router
from app.resources.uploads.limits import UploadSizeLimit
from app.resources.uploads.views import router as uploads_router
from app.utils.db.postgres import get_engine
from app.utils.db.psycopg_pool import create_pool
from app.utils.errors import UnexpectedErrors, register_error_handlers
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
    # Without the schema there are no /docs and /redoc either. Locally they stay on.
    public = get_settings().vercel
    openapi_url = None if public else "/openapi.json"
    app = FastAPI(title="Creative Copilot API", lifespan=lifespan, openapi_url=openapi_url)
    # The last one added is the outermost: CORS headers are put on error responses too.
    app.add_middleware(UploadSizeLimit)
    app.add_middleware(UnexpectedErrors)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_error_handlers(app)
    app.include_router(health_router)
    if not public:
        app.include_router(worker_router)
    app.include_router(chats_router)
    app.include_router(chat_router)
    app.include_router(uploads_router)
    return app


app = create_app()
