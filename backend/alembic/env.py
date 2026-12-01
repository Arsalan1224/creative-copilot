import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection

from app.resources.ads import models as ads_models  # noqa: F401
from app.resources.chat import models as chat_models  # noqa: F401
from app.resources.ingestion import models as ingestion_models  # noqa: F401
from app.resources.uploads import models as uploads_models  # noqa: F401
from app.utils import rate_limit  # noqa: F401
from app.utils.db.base_model import Base
from app.utils.db.postgres import get_engine

# Every models module is imported above so autogenerate can see its tables.

fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def is_ours(name: str | None, kind: str, _parents) -> bool:
    """LangGraph manages its own tables."""
    return kind != "table" or not (name or "").startswith("checkpoint")


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, include_name=is_ours)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    engine = get_engine()
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


asyncio.run(main())
