"""Read-only ad queries. All numbers are calculated in SQL; these become the agent's tools."""

from collections.abc import Sequence
from datetime import date

from sqlalchemy import ColumnElement, Numeric, cast, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.ads.models import ad_metrics
from app.resources.ads.periods import resolve_period
from app.resources.ads.schemas import (
    AdFilters,
    AdLookup,
    AdOut,
    AggregateQuery,
    AggregateResult,
    GroupOut,
    RankQuery,
    RankResult,
)
from app.utils.clock import today

_c = ad_metrics.c

# metric -> (numerator, denominator). Groups use the ratio of sums, not the average of
# ratios, so a tiny ad does not count as much as a big one.
_RATIOS = {
    "ctr": (_c.clicks, _c.impressions),
    "roas": (_c.revenue, _c.spend),
    "cost_per_purchase": (_c.spend, _c.purchases),
    "cpc": (_c.spend, _c.clicks),
    "conversion_rate": (_c.purchases, _c.clicks),
}
_TOTALS = (_c.spend, _c.impressions, _c.clicks, _c.purchases, _c.revenue)
_GROUPS: dict[str, ColumnElement[str]] = {
    "campaign": _c.campaign,
    "format": _c.format,
    "cta": _c.cta,
    "launch_month": func.to_char(_c.launched_on, literal_column("'YYYY-MM'")),
}


async def rank_ads(session: AsyncSession, query: RankQuery) -> RankResult:
    """The top (or bottom) ads by one metric. Ads without that metric come last."""
    date_from, date_to = _dates(query)
    conditions = _conditions(query, date_from, date_to)
    metric = _c[query.metric]
    ordering = metric.desc() if query.order == "desc" else metric.asc()

    total = await session.scalar(select(func.count()).select_from(ad_metrics).where(*conditions))
    rows = await session.execute(
        select(ad_metrics)
        .where(*conditions)
        .order_by(ordering.nulls_last(), _c.ad_id)
        .limit(query.limit)
    )
    return RankResult(
        metric=query.metric,
        order=query.order,
        launched_from=date_from,
        launched_to=date_to,
        total_matching=total or 0,
        ads=[AdOut.model_validate(row) for row in rows],
    )


async def get_ads(session: AsyncSession, ad_ids: Sequence[str]) -> AdLookup:
    """Ads in the order asked for, plus the ids that don't exist."""
    wanted = list(dict.fromkeys(ad_id.strip().upper() for ad_id in ad_ids))
    rows = await session.execute(select(ad_metrics).where(_c.ad_id.in_(wanted)))
    found = {row.ad_id: AdOut.model_validate(row) for row in rows}
    return AdLookup(
        ads=[found[ad_id] for ad_id in wanted if ad_id in found],
        not_found=[ad_id for ad_id in wanted if ad_id not in found],
    )


async def aggregate_metrics(session: AsyncSession, query: AggregateQuery) -> AggregateResult:
    """Totals and ratios for all matching ads, or per group. No matching ads, no groups."""
    date_from, date_to = _dates(query)
    group = _GROUPS.get(query.group_by or "", literal_column("'all'"))
    ratios = [
        (cast(func.sum(top), Numeric) / func.nullif(func.sum(bottom), 0)).label(name)
        for name, (top, bottom) in _RATIOS.items()
    ]
    statement = (
        select(
            group.label("group"),
            func.count().label("ads"),
            *(func.sum(column).label(column.name) for column in _TOTALS),
            *ratios,
        )
        .select_from(ad_metrics)
        .where(*_conditions(query, date_from, date_to))
        .having(func.count() > 0)
    )
    if query.group_by:
        statement = statement.group_by(group).order_by(group)
    rows = await session.execute(statement)
    return AggregateResult(
        launched_from=date_from,
        launched_to=date_to,
        groups=[GroupOut.model_validate(row) for row in rows],
    )


async def list_campaigns(session: AsyncSession) -> list[str]:
    return list(await session.scalars(select(_c.campaign).distinct().order_by(_c.campaign)))


def _dates(filters: AdFilters) -> tuple[date | None, date | None]:
    if filters.period:
        return resolve_period(filters.period, today())
    return filters.date_from, filters.date_to


def _conditions(
    filters: AdFilters, date_from: date | None, date_to: date | None
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if date_from:
        conditions.append(_c.launched_on >= date_from)
    if date_to:
        conditions.append(_c.launched_on <= date_to)
    if filters.campaign:
        conditions.append(func.lower(_c.campaign) == filters.campaign.strip().lower())
    if filters.format:
        conditions.append(_c.format == filters.format)
    return conditions
