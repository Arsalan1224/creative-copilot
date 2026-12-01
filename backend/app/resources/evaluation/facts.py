"""The right answers, worked out from the ads table when the evaluation runs.

Written as plain SQL on the table itself, apart from the app's own queries and view, so that a
mistake there is found and not repeated.
"""

from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.ads.periods import resolve_period
from app.utils.clock import today

BRIEFED_CAMPAIGN = "Winter Launch 2026"


class AdFact(NamedTuple):
    ad_id: str
    ad_name: str
    value: float


async def load_facts(session: AsyncSession) -> dict[str, Any]:
    first, last = resolve_period("last_month", today())
    roas = await _ads(
        session,
        "revenue / spend",
        "WHERE launched_on BETWEEN :first AND :last ORDER BY value DESC LIMIT 5",
        first=first,
        last=last,
    )
    ctr = await _ads(session, "clicks::numeric / impressions", "ORDER BY value DESC LIMIT 5")
    cheapest = await _ads(
        session,
        "spend / NULLIF(purchases, 0)",
        "WHERE ad_id = ANY(:ids) AND purchases > 0 ORDER BY value LIMIT 1",
        ids=[ad.ad_id for ad in ctr],
    )
    best = await _ads(
        session,
        "revenue / spend",
        "WHERE campaign = :campaign ORDER BY value DESC LIMIT 1",
        campaign=BRIEFED_CAMPAIGN,
    )
    hook = await session.scalar(
        text("SELECT hook FROM ads WHERE ad_id = :id"), {"id": best[0].ad_id}
    )
    spend, revenue = (
        await session.execute(
            text("SELECT sum(spend), sum(revenue) FROM ads WHERE campaign = 'Summer Sale 2026'")
        )
    ).one()
    formats = {
        row.format: float(row.ctr)
        for row in await session.execute(
            text(
                "SELECT format, 100.0 * sum(clicks) / sum(impressions) AS ctr "
                "FROM ads GROUP BY format"
            )
        )
    }
    return {
        "top_roas_last_month": roas,
        "top_roas_last_month_values": [ad.value for ad in roas],
        "top_ctr": ctr,
        "cheapest_of_top_ctr": cheapest,
        "cheapest_of_top_ctr_value": [cheapest[0].value],
        "summer_sale_values": [float(spend), float(revenue / spend)],
        "ctr_by_format": formats,
        "ctr_by_format_values": list(formats.values()),
        "better_format": max(formats, key=formats.get),
        "best_of_briefed_campaign": best,
        "best_of_briefed_campaign_hook": hook,
    }


def fill(reference: str, facts: dict[str, Any]) -> str:
    return reference.format(**{name: _in_words(value) for name, value in facts.items()})


def _in_words(value: Any) -> str:
    if isinstance(value, list) and value and isinstance(value[0], AdFact):
        return ", ".join(f"{ad.ad_id} ({ad.ad_name})" for ad in value)
    if isinstance(value, dict):
        return ", ".join(f"{name} {number:.2f}%" for name, number in value.items())
    return str(value)


async def _ads(session: AsyncSession, metric: str, rest: str, **values: Any) -> list[AdFact]:
    query = text(f"SELECT ad_id, ad_name, {metric} AS value FROM ads {rest}")
    rows = await session.execute(query, values)
    return [AdFact(row.ad_id, row.ad_name, float(row.value)) for row in rows]
