from datetime import date
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, Column, MetaData, Numeric, Table
from sqlalchemy.orm import Mapped, mapped_column

from app.utils.db.base_model import Base


class Ad(Base):
    """One ad with its lifetime results. Money is in PKR."""

    __tablename__ = "ads"
    __table_args__ = (
        CheckConstraint("format IN ('video', 'image')", name="ads_format"),
        CheckConstraint("(format = 'video') = (duration_s IS NOT NULL)", name="ads_duration"),
        CheckConstraint(
            "spend >= 0 AND impressions >= 0 AND clicks >= 0 AND purchases >= 0 AND revenue >= 0",
            name="ads_not_negative",
        ),
    )

    ad_id: Mapped[str] = mapped_column(primary_key=True)
    ad_name: Mapped[str]
    campaign: Mapped[str]
    format: Mapped[str]
    duration_s: Mapped[int | None]
    hook: Mapped[str]
    cta: Mapped[str]
    launched_on: Mapped[date]
    spend: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    impressions: Mapped[int] = mapped_column(BigInteger)
    clicks: Mapped[int] = mapped_column(BigInteger)
    purchases: Mapped[int] = mapped_column(BigInteger)
    revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2))


# The view from migration 0002: every ads column plus the calculated metrics.
# It has its own MetaData so Alembic does not mistake it for a table to create.
ad_metrics = Table(
    "ad_metrics",
    MetaData(),
    *(Column(column.name, column.type) for column in Ad.__table__.columns),
    *(
        Column(name, Numeric)
        for name in ("ctr", "roas", "cost_per_purchase", "cpc", "conversion_rate")
    ),
)
