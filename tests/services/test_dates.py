"""Tests for services/dates.py: course length for every-N-days schedules and the first intake day."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from services.dates import first_intake_date, total_doses


class TestTotalDoses:
    @pytest.mark.parametrize(
        ("days", "interval", "per_day", "expected"),
        [
            (5, 1, 1, 5),
            (5, 1, 2, 10),
            (14, 3, 1, 5),
            (30, 7, 1, 5),
            (7, 7, 1, 1),
            (8, 7, 2, 4),
            (10, 0, 1, 10),  # a bad interval is treated as daily
        ],
    )
    def test_counts_intake_days_times_slots(self, days, interval, per_day, expected):
        assert total_doses(days, interval, per_day) == expected


class TestFirstIntakeDate:
    tz = ZoneInfo("Europe/Kyiv")

    def test_today_when_a_slot_is_still_ahead(self):
        now = datetime(2026, 3, 10, 8, 0, tzinfo=self.tz)
        assert first_intake_date(["07:00", "20:00"], "Europe/Kyiv", now) == date(2026, 3, 10)

    def test_tomorrow_when_every_slot_has_passed(self):
        now = datetime(2026, 3, 10, 21, 0, tzinfo=self.tz)
        assert first_intake_date(["07:00", "20:00"], "Europe/Kyiv", now) == date(2026, 3, 11)

    def test_uses_the_users_timezone_not_utc(self):
        # 22:30 UTC on Mar 10 is already 00:30 on Mar 11 in Kyiv -> 09:00 is still ahead "today" (Mar 11)
        now = datetime(2026, 3, 10, 22, 30, tzinfo=ZoneInfo("UTC"))
        assert first_intake_date(["09:00"], "Europe/Kyiv", now) == date(2026, 3, 11)
