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
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings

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
        subprocess.run(
            ["alembic", "upgrade", "head"], env={**os.environ, "DATABASE_URL": url}, check=True
        )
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
