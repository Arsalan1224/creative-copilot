from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.resources.ads.models import Ad
from scripts import seed_ads
from scripts.seed_ads import CAMPAIGNS, build_ads, seed

DAYS = [date(2026, 12, 1), date(2027, 1, 31), date(2028, 3, 31)]


@pytest.mark.parametrize("day", DAYS)
def test_launch_dates(day):
    ads = build_ads(day)
    assert all(day - timedelta(days=90) <= ad["launched_on"] < day for ad in ads)
    last_day = day.replace(day=1) - timedelta(days=1)
    last_month = [ad for ad in ads if last_day.replace(day=1) <= ad["launched_on"] <= last_day]
    assert len(last_month) >= 8


def test_shape_of_the_data():
    ads = build_ads(DAYS[0])
    assert len(ads) == len({ad["ad_id"] for ad in ads}) == 40
    assert len({ad["campaign"] for ad in ads}) == 4
    videos = [ad for ad in ads if ad["format"] == "video"]
    assert 22 <= len(videos) <= 26  # about 60%
    assert all(6 <= ad["duration_s"] <= 60 for ad in videos)
    assert all(ad["duration_s"] is None for ad in ads if ad["format"] == "image")


def test_no_ties():
    ads = build_ads(DAYS[0])
    assert len({round(ad["clicks"] / ad["impressions"] * 100, 2) for ad in ads}) == 40
    assert len({round(ad["revenue"] / ad["spend"], 2) for ad in ads}) == 40


def test_the_best_ctrs_mix_hooks_that_follow_and_break_the_rules():
    ads = build_ads(DAYS[0])
    best = sorted(ads, key=lambda ad: ad["clicks"] / ad["impressions"], reverse=True)[:5]
    breaking = {c.hook for group in CAMPAIGNS.values() for c in group if "break" in c.tags}
    assert sum(ad["hook"] in breaking for ad in best) == 3


def test_numbers_do_not_depend_on_the_day():
    def without_date(day):
        return [{k: v for k, v in ad.items() if k != "launched_on"} for ad in build_ads(day)]

    assert without_date(DAYS[0]) == without_date(DAYS[1])


@pytest.mark.asyncio
async def test_running_twice_keeps_40_rows(session, monkeypatch):
    monkeypatch.setattr(seed_ads, "today", lambda: DAYS[0])
    assert await seed(session) == 40
    assert await seed(session) == 0
    assert await seed(session, reset=True) == 40
    assert await session.scalar(select(func.count()).select_from(Ad)) == 40
