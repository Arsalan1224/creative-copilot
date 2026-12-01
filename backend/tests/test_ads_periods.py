from datetime import UTC, date, datetime

import pytest

from app.config import Settings
from app.resources.ads.periods import resolve_period
from app.utils import clock


@pytest.mark.parametrize(
    ("period", "today", "expected"),
    [
        ("last_month", date(2026, 12, 1), (date(2026, 11, 1), date(2026, 11, 30))),
        ("last_month", date(2027, 1, 15), (date(2026, 12, 1), date(2026, 12, 31))),
        ("last_month", date(2028, 3, 31), (date(2028, 2, 1), date(2028, 2, 29))),
        ("this_month", date(2026, 12, 1), (date(2026, 12, 1), date(2026, 12, 1))),
        ("last_7_days", date(2027, 1, 3), (date(2026, 12, 28), date(2027, 1, 3))),
        ("last_30_days", date(2026, 12, 1), (date(2026, 11, 2), date(2026, 12, 1))),
    ],
)
def test_periods(period, today, expected):
    assert resolve_period(period, today) == expected


def test_today_follows_the_business_time_zone(monkeypatch):
    class LateEvening(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 30, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(clock, "datetime", LateEvening)
    monkeypatch.setattr(clock, "get_settings", lambda: Settings(app_timezone="Asia/Karachi"))
    assert clock.today() == date(2026, 12, 1)


def test_today_can_be_fixed(monkeypatch):
    monkeypatch.setattr(clock, "get_settings", lambda: Settings(app_today=date(2027, 1, 15)))
    assert clock.today() == date(2027, 1, 15)
