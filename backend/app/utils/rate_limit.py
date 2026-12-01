"""Limits for a public demo, counted in Postgres so that they hold across all servers.

Uses are recorded apart from the data, so deleting a chat or a file does not give them back.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Index, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.utils.db.base_model import Base

# Google's free quota starts again at midnight there.
_QUOTA_ZONE = ZoneInfo("America/Los_Angeles")


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (Index("usage_events_kind", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


async def use(session: AsyncSession, kind: str, *, limit: int, window: timedelta) -> bool:
    """Records one use, or returns False if there were too many.

    A kind may name one visitor ("chat_day:abc"). Old uses of all its visitors are deleted, so
    that those who never return leave nothing behind.
    """
    base = kind.partition(":")[0]
    # One at a time until the transaction ends, or questions sent together would not see each
    # other and all be let through.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(base, 2))))
    same = or_(UsageEvent.kind == base, UsageEvent.kind.startswith(f"{base}:", autoescape=True))
    is_old = UsageEvent.created_at <= func.now() - window
    await session.execute(delete(UsageEvent).where(same, is_old))
    count = select(func.count()).select_from(UsageEvent).where(UsageEvent.kind == kind)
    if (await session.scalar(count) or 0) >= limit:
        return False
    session.add(UsageEvent(kind=kind))
    return True


def quota_day(now: datetime | None = None) -> tuple[timedelta, timedelta]:
    """How long Google's quota day has lasted, and how long until the next one."""
    now = now or datetime.now(UTC)
    start = now.astimezone(_QUOTA_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    # In UTC, because a day with a clock change does not have 24 hours.
    end = (start + timedelta(days=1)).astimezone(UTC)
    return now - start.astimezone(UTC), end - now
