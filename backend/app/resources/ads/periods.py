"""Turns a named period into dates, so the model never works out dates itself."""

from datetime import date, timedelta
from typing import Literal

Period = Literal["this_month", "last_month", "last_7_days", "last_30_days", "last_90_days"]

ROLLING_DAYS = {"last_7_days": 7, "last_30_days": 30, "last_90_days": 90}


def resolve_period(period: Period, today: date) -> tuple[date, date]:
    """First and last day of the period, both included."""
    if period == "this_month":
        return today.replace(day=1), today
    if period == "last_month":
        last_day = today.replace(day=1) - timedelta(days=1)
        return last_day.replace(day=1), last_day
    return today - timedelta(days=ROLLING_DAYS[period] - 1), today
