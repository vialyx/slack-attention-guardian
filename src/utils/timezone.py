"""Timezone and work-hours utilities."""

from __future__ import annotations

from datetime import datetime

import pytz


def is_work_hours(
    timezone: str = "UTC",
    work_start: int = 9,
    work_end: int = 18,
    now: datetime | None = None,
) -> bool:
    """
    Return True if the current local time (in the given timezone) is within
    work hours and not on a weekend (Saturday=5, Sunday=6).
    """
    try:
        tz = pytz.timezone(timezone)
    except pytz.UnknownTimeZoneError:
        tz = pytz.UTC

    ref = now or datetime.utcnow()
    if ref.tzinfo is None:
        # Treat naive datetimes as UTC
        ref = ref.replace(tzinfo=pytz.UTC)
    local_now = ref.astimezone(tz)
    # Weekend check
    if local_now.weekday() >= 5:
        return False
    return work_start <= local_now.hour < work_end


def next_work_morning(
    timezone: str = "UTC",
    work_start: int = 9,
) -> datetime:
    """
    Return the next work-morning datetime (in UTC) when reminders can resume.
    If currently before work hours, returns today at work_start.
    If currently after work hours or weekend, returns next weekday at work_start.
    """
    try:
        tz = pytz.timezone(timezone)
    except pytz.UnknownTimeZoneError:
        tz = pytz.UTC

    from datetime import timedelta

    now_local = datetime.now(tz)
    candidate = now_local.replace(hour=work_start, minute=0, second=0, microsecond=0)

    if candidate <= now_local:
        candidate += timedelta(days=1)

    # Skip weekends
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)

    return candidate.astimezone(pytz.UTC).replace(tzinfo=None)
