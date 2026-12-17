"""
Canonical flexible date parser, shared across handlers/prescriptions/utils.py
(user-typed dates like "15.03.26" or ISO format).
"""

import math
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

_DATE_FORMATS = ("%d.%m.%y", "%d.%m.%Y", "%Y-%m-%d")


def parse_date_flexible(text: str) -> date | None:
    text = text.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def total_doses(days: int, interval_days: int, times_per_day: int) -> int:
    """Doses in a course of `days` calendar days taken every `interval_days` days.

    The first intake day counts, so 14 days every 3 days -> days 0, 3, 6, 9, 12 = 5 intake days.
    """
    return math.ceil(days / max(interval_days, 1)) * max(times_per_day, 1)


def first_intake_date(times: Iterable[str], tz_name: str, now: datetime | None = None) -> date:
    """Anchor date of an every-N-days course: today in the user's timezone, or tomorrow
    if every scheduled time has already passed today."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Europe/Kyiv")
    local_now = now.astimezone(tz) if now else datetime.now(tz)
    for t in times:
        try:
            hour, minute = map(int, t.split(":"))
        except ValueError:
            continue
        if (hour, minute) > (local_now.hour, local_now.minute):
            return local_now.date()
    return local_now.date() + timedelta(days=1)
