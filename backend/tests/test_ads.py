from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import insert, text

from app.resources.ads import services
from app.resources.ads.models import Ad
from app.resources.ads.schemas import AdOut, AggregateQuery, RankQuery
from scripts.seed_ads import build_ads

TODAY = date(2026, 12, 1)


def make_ad(ad_id: str, **changes) -> dict:
    """The example row from the brief, with changes."""
    return {
        "ad_id": ad_id,
        "ad_name": "Summer sale, customer testimonial",
        "campaign": "Summer Sale 2026",
        "format": "video",
        "duration_s": 28,
        "hook": "I almost returned it, then…",
        "cta": "Shop now",
        "launched_on": date(2026, 10, 14),
        "spend": Decimal(85_000),
        "impressions": 412_000,
        "clicks": 5_350,
        "purchases": 96,
        "revenue": Decimal(310_000),
        **changes,
    }


NO_SALES = {"purchases": 0, "revenue": Decimal(0)}
ADS = [
    make_ad("AD-0001"),
    make_ad("AD-0002", campaign="Winter", launched_on=date(2026, 11, 1), spend=Decimal(10_000)),
    make_ad(
        "AD-0003",
        campaign="Winter",
        format="image",
        duration_s=None,
        launched_on=date(2026, 11, 30),
        **NO_SALES,
    ),
    make_ad("AD-0004", launched_on=TODAY, spend=Decimal(0), impressions=0, clicks=0, **NO_SALES),
]


@pytest_asyncio.fixture
async def ads(session, monkeypatch):
    monkeypatch.setattr(services, "today", lambda: TODAY)
    await session.execute(insert(Ad), ADS)
    return session


@pytest.mark.asyncio
async def test_metrics_match_hand_calculated_values(ads):
    ad = (await services.get_ads(ads, ["AD-0001"])).ads[0]
    assert ad.roas == 3.65  # 310000 / 85000 = 3.6471
    assert ad.ctr_percent == 1.30  # 5350 / 412000 = 1.2985 %
    assert ad.cost_per_purchase == 885.42  # 85000 / 96 = 885.4167
    assert ad.cpc == 15.89  # 85000 / 5350 = 15.8879
    assert ad.conversion_rate_percent == 1.79  # 96 / 5350 = 1.7944 %


@pytest.mark.asyncio
async def test_metrics_that_cannot_be_calculated_are_none(ads):
    no_purchases, no_impressions = (await services.get_ads(ads, ["AD-0003", "AD-0004"])).ads
    assert no_purchases.cost_per_purchase is None
    assert no_purchases.roas == 0
    assert no_impressions.ctr_percent is None
    assert no_impressions.roas is None
    assert no_impressions.cpc is None
    assert no_impressions.conversion_rate_percent is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order", "first"), [("asc", ["AD-0002", "AD-0001"]), ("desc", ["AD-0001", "AD-0002"])]
)
async def test_ads_without_the_metric_rank_last(ads, order, first):
    result = await services.rank_ads(ads, RankQuery(metric="cost_per_purchase", order=order))
    assert [ad.ad_id for ad in result.ads] == [*first, "AD-0003", "AD-0004"]


@pytest.mark.asyncio
async def test_last_month_includes_its_first_and_last_day_only(ads):
    result = await services.rank_ads(ads, RankQuery(metric="roas", period="last_month"))
    assert [ad.ad_id for ad in result.ads] == ["AD-0002", "AD-0003"]
    assert (result.launched_from, result.launched_to) == (date(2026, 11, 1), date(2026, 11, 30))
    assert result.total_matching == 2


@pytest.mark.asyncio
async def test_campaign_and_format_filters(ads):
    result = await services.rank_ads(
        ads, RankQuery(metric="spend", campaign=" winter ", format="image")
    )
    assert [ad.ad_id for ad in result.ads] == ["AD-0003"]
    nothing = await services.rank_ads(ads, RankQuery(metric="spend", campaign="unknown"))
    assert (nothing.ads, nothing.total_matching) == ([], 0)


@pytest.mark.asyncio
async def test_limit_does_not_change_the_total(ads):
    result = await services.rank_ads(ads, RankQuery(metric="spend", limit=1))
    assert len(result.ads) == 1
    assert result.total_matching == 4


@pytest.mark.asyncio
async def test_get_ads_keeps_the_order_and_reports_unknown_ids(ads):
    result = await services.get_ads(ads, ["ad-0003", "AD-9999", "AD-0001", "AD-0003"])
    assert [ad.ad_id for ad in result.ads] == ["AD-0003", "AD-0001"]
    assert result.not_found == ["AD-9999"]


@pytest.mark.asyncio
async def test_groups_use_the_ratio_of_sums(ads):
    result = await services.aggregate_metrics(ads, AggregateQuery(group_by="campaign"))
    winter = next(group for group in result.groups if group.group == "Winter")
    assert winter.ads == 2
    assert winter.roas == 3.26  # (310000 + 0) / (10000 + 85000); average of ratios: 15.5


@pytest.mark.asyncio
async def test_totals_of_one_ad_match_the_view(ads):
    ad = (await services.get_ads(ads, ["AD-0001"])).ads[0]
    result = await services.aggregate_metrics(ads, AggregateQuery(date_to=date(2026, 10, 31)))
    group = result.groups[0]
    shared = set(type(group).model_fields) & set(type(ad).model_fields)
    assert len(shared) == 10
    assert group.model_dump(include=shared) == ad.model_dump(include=shared)


@pytest.mark.asyncio
@pytest.mark.parametrize("group_by", [None, "campaign", "format", "cta", "launch_month"])
async def test_every_grouping_covers_all_ads(ads, group_by):
    result = await services.aggregate_metrics(ads, AggregateQuery(group_by=group_by))
    assert sum(group.ads for group in result.groups) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("group_by", [None, "campaign"])
async def test_aggregating_nothing_returns_no_groups(ads, group_by):
    query = AggregateQuery(campaign="unknown", group_by=group_by)
    assert (await services.aggregate_metrics(ads, query)).groups == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "formula",
    [
        ("roas", "revenue / spend"),
        ("ctr", "clicks * 1.0 / impressions"),
        ("cost_per_purchase", "spend / NULLIF(purchases, 0)"),
    ],
)
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ranking_the_seed_matches_hand_written_sql(session, monkeypatch, formula, order):
    metric, sql = formula
    monkeypatch.setattr(services, "today", lambda: TODAY)
    await session.execute(insert(Ad), build_ads(TODAY))
    rows = await session.execute(
        text(
            "SELECT ad_id FROM ads WHERE launched_on >= '2026-11-01' AND launched_on < "
            f"'2026-12-01' ORDER BY {sql} {order} NULLS LAST LIMIT 5"
        )
    )
    expected = list(rows.scalars())
    assert len(expected) == 5
    query = RankQuery(metric=metric, order=order, period="last_month", limit=5)
    result = await services.rank_ads(session, query)
    assert [ad.ad_id for ad in result.ads] == expected


@pytest.mark.parametrize(
    "arguments",
    [
        {"metric": "profit"},
        {"metric": "roas", "limit": 21},
        {"metric": "roas", "limit": 0},
        {"metric": "roas", "period": "last_month", "date_from": "2026-01-01"},
        {"metric": "roas", "date_from": "2026-02-01", "date_to": "2026-01-01"},
        {"metric": "roas", "campain": "typo"},
    ],
)
def test_bad_arguments_are_rejected(arguments):
    with pytest.raises(ValidationError):
        RankQuery(**arguments)


@pytest.mark.parametrize(
    ("hook", "words", "emoji", "marks"),
    [
        ("STOP SCROLLING! You are washing towels WRONG 😱😱😱", 7, 3, 1),
        ("Feel the weave — before you buy.", 6, 0, 0),
        ("", 0, 0, 0),
    ],
)
def test_hooks_are_counted_by_code(hook, words, emoji, marks):
    counts = AdOut.model_construct(hook=hook).hook_counts
    assert counts == {"words": words, "emoji": emoji, "exclamation_marks": marks}
