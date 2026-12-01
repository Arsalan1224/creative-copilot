"""Database tests run against a real Postgres, in their own database with the real migrations.

They are skipped when Postgres is not running, unless REQUIRE_DB is set (CI).
"""

import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings
from app.utils.db import postgres, psycopg_pool

# Tests must never send traces to a real project.
for _key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
    os.environ.pop(_key, None)
get_settings.cache_clear()

LOCAL_HOSTS = {"db", "localhost", "127.0.0.1"}
TEST_DB = "copilot_test"


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """Creates the test database, migrates it, and drops it afterwards."""
    server = get_settings().psycopg_url
    if urlsplit(server).hostname not in LOCAL_HOSTS:
        pytest.skip("database tests only run against a local database")
    try:
        admin = psycopg.connect(server, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip("Postgres is not running")
    url = urlunsplit(urlsplit(server)._replace(path=f"/{TEST_DB}"))
    try:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
        for command in (
            ["alembic", "upgrade", "head"],
            ["python", "-m", "scripts.setup_checkpoints"],
        ):
            subprocess.run(command, env={**os.environ, "DATABASE_URL": url}, check=True)
        yield url
        admin.execute(f"DROP DATABASE {TEST_DB} WITH (FORCE)")
    finally:
        admin.close()


@pytest_asyncio.fixture
async def session(database_url: str) -> AsyncIterator[AsyncSession]:
    """Everything a test writes is rolled back."""
    engine = create_async_engine(
        Settings(database_url=database_url).sqlalchemy_url, poolclass=NullPool
    )
    async with engine.connect() as connection:
        transaction = await connection.begin()
        async with AsyncSession(bind=connection) as session:
            yield session
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
def db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """For code that commits by itself: points the app at the test database, emptied afterwards."""
    for module in (postgres, psycopg_pool):
        monkeypatch.setattr(module, "get_settings", lambda: Settings(database_url=database_url))
    postgres.get_engine.cache_clear()
    postgres.get_sync_engine.cache_clear()
    yield
    with postgres.get_sync_engine().begin() as connection:
        connection.execute(text("TRUNCATE documents, conversations, ads, usage_events CASCADE"))
    postgres.get_sync_engine().dispose()
    postgres.get_engine.cache_clear()
    postgres.get_sync_engine.cache_clear()
