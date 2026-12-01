"""Fills the ads table with 40 synthetic ads. All names and numbers are made up.

Run: docker compose run --rm api python -m scripts.seed_ads
Does nothing if ads already exist. Add --reset to replace them, which also moves the
launch dates up to the current day.
"""

import argparse
import asyncio
import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, NamedTuple

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.ads.models import Ad
from app.resources.ads.periods import resolve_period
from app.utils.clock import today
from app.utils.db.postgres import get_engine

SEED = 42
WINDOW_DAYS = 90
LAST_MONTH_ADS = 12  # guaranteed to be launched in the last calendar month


class Creative(NamedTuple):
    format: str
    name: str
    hook: str
    cta: str
    tags: frozenset[str] = frozenset()


# Breaks the brand guide on purpose (capitals, "cheapest", emoji, unverified claims).
BREAK = frozenset({"break"})
# Ends up among the five best CTRs.
TOP = frozenset({"top_ctr"})
NO_SALES = frozenset({"no_sales"})

CAMPAIGNS = {
    "Summer Sale 2026": [
        Creative("video", "customer testimonial", "I almost returned it, then…", "Shop now"),
        Creative(
            "video", "price shout", "CHEAPEST BEDSHEETS IN PAKISTAN!!!", "Buy now", TOP | BREAK
        ),
        Creative("image", "breathable cotton", "Cotton that breathes when you can't.", "Shop now"),
        Creative("video", "heat test", "We left this sheet in the sun for a week.", "See how"),
        Creative("image", "emoji burst", "🔥🔥🔥 Summer deals 😍😍 hurry 🏃🏃", "Grab it", BREAK),
        Creative("video", "room refresh", "One room. Ten minutes. A new mood.", "Shop now"),
        Creative("video", "power cut", "The power goes out at 2 pm. Now what?", "Learn more", TOP),
        Creative("image", "linen close-up", "Feel the weave before you buy.", "Explore"),
        Creative("video", "packing guide", "Three things we always pack for Murree.", "See how"),
        Creative("image", "colour story", "Four colours, taken from one mango.", "Explore"),
    ],
    "Winter Launch 2026": [
        Creative(
            "video",
            "doctor claim",
            "Doctors say this blanket cures insomnia.",
            "Buy now",
            TOP | BREAK,
        ),
        Creative("video", "cold night", "Remember the first cold night last year?", "Shop now"),
        Creative("image", "weight guide", "Which blanket weight suits your room?", "Find yours"),
        Creative(
            "video", "family quilt", "My grandmother had one rule about quilts.", "Watch more"
        ),
        Creative(
            "image", "guarantee claim", "100% GUARANTEED warmest quilt on earth", "Buy now", BREAK
        ),
        Creative("video", "making of", "It takes 14 hours to stitch one of these.", "See how"),
        Creative(
            "video", "tea at six", "Six in the evening, tea, and this throw.", "Shop now", TOP
        ),
        Creative("image", "layering", "Layer one, two, three. Done.", "Explore"),
        Creative(
            "video", "early access", "The winter range opens on Friday.", "Get notified", NO_SALES
        ),
        Creative("image", "gift box", "For the friend who is always cold.", "Shop gifts"),
    ],
    "Everyday Essentials": [
        Creative("video", "wash test", "We washed this towel fifty times.", "See the result"),
        Creative("image", "towel set", "A towel set that still fits in the drawer.", "Shop now"),
        Creative(
            "video",
            "shock hook",
            "STOP SCROLLING! You are washing towels WRONG 😱😱😱",
            "Click here",
            TOP | BREAK,
        ),
        Creative("video", "morning routine", "Five minutes saved, every morning.", "Shop now"),
        Creative("image", "pillow guide", "Side sleeper? Start with this one.", "Find yours"),
        Creative("video", "small kitchen", "A small kitchen can still breathe.", "Explore"),
        Creative("image", "competitor dig", "Other brands are lying to you.", "Buy now", BREAK),
        Creative("video", "fold with me", "Fold a fitted sheet in 20 seconds.", "See how"),
        Creative("image", "plain white", "White sheets, without the worry.", "Shop now"),
        Creative("video", "student move", "Moving into your first flat?", "Build a set"),
    ],
    "Loyalty Club": [
        Creative(
            "video", "member story", "She has bought from us for nine years.", "Join the club"
        ),
        Creative("image", "points explained", "Every order adds up. Here is how.", "Learn more"),
        Creative("video", "behind the club", "Who picks the members' colours?", "Watch more"),
        Creative(
            "video",
            "miracle claim",
            "Scientifically proven to change your life!!!",
            "Join now",
            BREAK,
        ),
        Creative(
            "image", "birthday gift", "Your birthday should come with a gift.", "Join the club"
        ),
        Creative("video", "first look", "Members saw this two days early.", "Join the club"),
        Creative("video", "repair service", "Torn seam? Send it back to us.", "Learn more"),
        Creative("image", "refer a friend", "Good sheets are better shared.", "Invite a friend"),
        Creative("video", "home visit", "Step inside a member's home.", "Watch more"),
        Creative("image", "thank you", "A thank you from our workshop.", "Join the club"),
    ],
}


def build_ads(as_of: date) -> list[dict[str, Any]]:
    """The same ads every time; only the launch dates depend on the day."""
    rng = random.Random(SEED)
    creatives = [(name, creative) for name, group in CAMPAIGNS.items() for creative in group]
    # Own generator: drawing dates must never change the numbers.
    launch_dates = _launch_dates(random.Random(SEED), as_of, len(creatives))
    used_ctr: set[float] = set()
    used_roas: set[float] = set()
    return [
        {
            "ad_id": f"AD-{number:04d}",
            "ad_name": f"{campaign.removesuffix(' 2026')}, {creative.name}",
            "campaign": campaign,
            "format": creative.format,
            "hook": creative.hook,
            "cta": creative.cta,
            "launched_on": launched_on,
            "duration_s": rng.randint(6, 60) if creative.format == "video" else None,
            **_results(rng, creative, used_ctr, used_roas),
        }
        for number, ((campaign, creative), launched_on) in enumerate(
            zip(creatives, launch_dates, strict=True), start=1
        )
    ]


def _launch_dates(rng: random.Random, as_of: date, count: int) -> list[date]:
    first, last = resolve_period("last_month", as_of)
    days_in_month = (last - first).days
    dates = [first + timedelta(days=rng.randint(0, days_in_month)) for _ in range(LAST_MONTH_ADS)]
    dates += [
        as_of - timedelta(days=rng.randint(1, WINDOW_DAYS)) for _ in range(count - LAST_MONTH_ADS)
    ]
    rng.shuffle(dates)
    return dates


def _results(
    rng: random.Random, creative: Creative, used_ctr: set[float], used_roas: set[float]
) -> dict[str, Any]:
    """Draws again until CTR and ROAS, as people see them, differ from every other ad."""
    while True:
        spend = rng.randrange(25_000, 250_000, 500)
        impressions = round(spend / rng.uniform(150, 280) * 1000)
        ctr = rng.uniform(3.1, 3.8) if "top_ctr" in creative.tags else rng.uniform(0.6, 2.9)
        clicks = round(impressions * ctr / 100)
        purchases = revenue = 0
        if "no_sales" not in creative.tags:
            # Hooks that break the rules get clicks but sell less.
            roas = rng.uniform(0.7, 2.4) if "break" in creative.tags else rng.uniform(1.2, 5.8)
            order_value = rng.randrange(2_200, 5_500, 50)
            purchases = max(1, round(spend * roas / order_value))
            revenue = purchases * order_value
        shown_ctr = round(clicks / impressions * 100, 2)
        shown_roas = round(revenue / spend, 2)
        if shown_ctr not in used_ctr and shown_roas not in used_roas:
            used_ctr.add(shown_ctr)
            used_roas.add(shown_roas)
            return {
                "spend": Decimal(spend),
                "impressions": impressions,
                "clicks": clicks,
                "purchases": purchases,
                "revenue": Decimal(revenue),
            }


async def seed(session: AsyncSession, *, reset: bool = False) -> int:
    """Returns how many ads were added. The caller commits."""
    if reset:
        await session.execute(delete(Ad))
    elif await session.scalar(select(func.count()).select_from(Ad)):
        return 0
    ads = build_ads(today())
    await session.execute(insert(Ad), ads)
    return len(ads)


async def main(reset: bool) -> None:
    async with AsyncSession(get_engine()) as session, session.begin():
        added = await seed(session, reset=reset)
    await get_engine().dispose()
    print(f"Added {added} ads" if added else "Ads already exist, nothing changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="replace all ads")
    asyncio.run(main(parser.parse_args().reset))
