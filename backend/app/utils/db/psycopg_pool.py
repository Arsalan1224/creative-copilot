"""Shared psycopg pool for the LangGraph checkpointer and health checks."""

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings


def create_pool() -> AsyncConnectionPool:
    # The LangGraph checkpointer needs autocommit and dict rows.
    # prepare_threshold=0 is the setting its own from_conn_string() uses.
    return AsyncConnectionPool(
        conninfo=get_settings().psycopg_url,
        min_size=1,
        max_size=5,
        open=False,
        timeout=10,
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
