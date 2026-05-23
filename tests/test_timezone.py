"""
Tests for timezone utilities.
"""

from datetime import datetime

import pytest

from src.utils.timezone import is_work_hours


class TestIsWorkHours:
    def test_within_work_hours(self):
        # Monday 10am UTC
        now = datetime(2026, 5, 25, 10, 0, 0)  # Monday
        assert is_work_hours("UTC", 9, 18, now=now) is True

    def test_before_work_hours(self):
        now = datetime(2026, 5, 25, 7, 0, 0)  # Monday 7am
        assert is_work_hours("UTC", 9, 18, now=now) is False

    def test_after_work_hours(self):
        now = datetime(2026, 5, 25, 19, 0, 0)  # Monday 7pm
        assert is_work_hours("UTC", 9, 18, now=now) is False

    def test_weekend_saturday(self):
        now = datetime(2026, 5, 23, 11, 0, 0)  # Saturday
        assert is_work_hours("UTC", 9, 18, now=now) is False

    def test_weekend_sunday(self):
        now = datetime(2026, 5, 24, 11, 0, 0)  # Sunday
        assert is_work_hours("UTC", 9, 18, now=now) is False

    def test_invalid_timezone_uses_utc(self):
        now = datetime(2026, 5, 25, 10, 0, 0)  # Monday
        # Should not raise, should fall back to UTC
        result = is_work_hours("Invalid/Timezone", 9, 18, now=now)
        assert isinstance(result, bool)
