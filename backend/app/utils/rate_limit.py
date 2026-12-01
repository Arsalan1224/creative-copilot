"""Limits for a public demo, counted in Postgres so that they hold across all servers.

Uses are recorded apart from the data, so deleting a chat or a file does not give them back.
"""

from datetime import datetime, timedelta

from sqlalchemy import DateTime, Index, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.utils.db.base_model import Base


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (Index("usage_events_kind", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


async def use(session: AsyncSession, kind: str, *, limit: int, window: timedelta) -> bool:
    """Records one use, or returns False if there were too many. Counts all visitors together."""
    is_old = UsageEvent.created_at <= func.now() - window
    await session.execute(delete(UsageEvent).where(UsageEvent.kind == kind, is_old))
    count = select(func.count()).select_from(UsageEvent).where(UsageEvent.kind == kind)
    if (await session.scalar(count) or 0) >= limit:
        return False
    session.add(UsageEvent(kind=kind))
    return True
