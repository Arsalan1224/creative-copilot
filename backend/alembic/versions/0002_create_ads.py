"""Create the ads table and the ad_metrics view."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ads",
        sa.Column("ad_id", sa.String(), primary_key=True),
        sa.Column("ad_name", sa.String(), nullable=False),
        sa.Column("campaign", sa.String(), nullable=False),
        sa.Column("format", sa.String(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("hook", sa.String(), nullable=False),
        sa.Column("cta", sa.String(), nullable=False),
        sa.Column("launched_on", sa.Date(), nullable=False),
        sa.Column("spend", sa.Numeric(14, 2), nullable=False),
        sa.Column("impressions", sa.BigInteger(), nullable=False),
        sa.Column("clicks", sa.BigInteger(), nullable=False),
        sa.Column("purchases", sa.BigInteger(), nullable=False),
        sa.Column("revenue", sa.Numeric(14, 2), nullable=False),
        sa.CheckConstraint("format IN ('video', 'image')", name="ads_format"),
        sa.CheckConstraint("(format = 'video') = (duration_s IS NOT NULL)", name="ads_duration"),
        sa.CheckConstraint(
            "spend >= 0 AND impressions >= 0 AND clicks >= 0 AND purchases >= 0 AND revenue >= 0",
            name="ads_not_negative",
        ),
    )
    # NULLIF turns a zero divisor into NULL, so the metric is "unknown" instead of an error.
    op.execute(
        """
        CREATE VIEW ad_metrics AS
        SELECT
            ad_id, ad_name, campaign, format, duration_s, hook, cta, launched_on,
            spend, impressions, clicks, purchases, revenue,
            clicks::numeric / NULLIF(impressions, 0) AS ctr,
            revenue / NULLIF(spend, 0) AS roas,
            spend / NULLIF(purchases, 0) AS cost_per_purchase,
            spend / NULLIF(clicks, 0) AS cpc,
            purchases::numeric / NULLIF(clicks, 0) AS conversion_rate
        FROM ads
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW ad_metrics")
    op.drop_table("ads")
