"""Bench-free tests for shift_window.afternoon_window (run: python -m pytest)."""
from datetime import timedelta

from opportunity_management.opportunity_management.shift_window import afternoon_window


def test_morning_shift_keeps_company_window():
    assert afternoon_window("09:00:00", "16:00:00", 60, 12) is None
    assert afternoon_window("09:00:00", "14:00:00", 60, 12) is None


def test_afternoon_shift_gets_its_own_window():
    w = afternoon_window("14:00:00", "16:00:00", 60, 12)
    assert w == {"start_hour": 14, "start_minute": 0, "open_hour": 13, "end_hour": 16}


def test_shift_starting_exactly_at_window_end_counts():
    assert afternoon_window("12:00:00", "16:00:00", 60, 12)["open_hour"] == 11


def test_timedelta_values_from_the_db():
    w = afternoon_window(timedelta(hours=14, minutes=30), timedelta(hours=16, minutes=30), 30, 12)
    assert w == {"start_hour": 14, "start_minute": 30, "open_hour": 14, "end_hour": 17}


def test_unset_company_window_or_overnight_shift_is_left_alone():
    assert afternoon_window("14:00:00", "16:00:00", 60, 0) is None
    assert afternoon_window("22:00:00", "06:00:00", 60, 12) is None
