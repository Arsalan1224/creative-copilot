"""The app's idea of "today". Containers run in UTC, so the business time zone is applied here."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import get_settings


def today() -> date:
    settings = get_settings()
    return settings.app_today or datetime.now(ZoneInfo(settings.app_timezone)).date()
