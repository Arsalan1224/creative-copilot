"""Stops the start-up if EMBEDDING_DIM no longer matches the database column."""

import sys

from sqlalchemy import text

from app.config import get_settings
from app.utils.db.postgres import get_sync_engine

_COLUMN_SIZE = text(
    "SELECT atttypmod FROM pg_attribute "
    "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'"
)


def problem() -> str | None:
    with get_sync_engine().connect() as connection:
        stored = connection.scalar(_COLUMN_SIZE)
    configured = get_settings().embedding_dim
    if stored == configured:
        return None
    return (
        f"EMBEDDING_DIM is {configured}, but the database stores vectors of size {stored}. "
        f"Set EMBEDDING_DIM={stored}, or start with an empty database and upload the files again."
    )


if __name__ == "__main__":
    sys.exit(problem())
