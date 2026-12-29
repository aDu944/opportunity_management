"""
Time-Off Leave (زمنية) is taken by the hour: ONE time-off is THREE hours, so the
yearly 12 are 36 hours, and a request costs only the hours between its two times
(Ahmed, 29 Dec 2026). ERPNext knows whole and half days only and charged every
request, one hour or three, a full time-off. See leave_application_override.
"""

import re

TIME_OFF_LEAVE = "Time-Off Leave - زمنية"
HOURS_PER_TIME_OFF = 3


def hm(value):
    """(hour, minute) from a Time value however it arrives: "14:00:00", a timedelta
    ("14:00:00"), or at insert from the mobile app a full datetime string."""
    m = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?(?:\.\d+)?\s*$", str(value or "").strip()) \
        or re.search(r"(\d{1,2}):(\d{2})", str(value or ""))
    return (int(m.group(1)) % 24, int(m.group(2))) if m else None


def _span(doc):
    """(start, end) in minutes for a one-day Time-Off with both times, else None."""
    if doc.get("leave_type") != TIME_OFF_LEAVE or str(doc.get("from_date")) != str(doc.get("to_date")):
        return None
    start, end = hm(doc.get("custom_from_time")), hm(doc.get("custom_to_time"))
    if not start or not end:
        return None
    return start[0] * 60 + start[1], end[0] * 60 + end[1]


def minutes(doc):
    """How long the time-off lasts, or None when it is not taken by the hour."""
    span = _span(doc)
    return span[1] - span[0] if span and span[1] > span[0] else None


def ends_before_it_starts(doc) -> bool:
    span = _span(doc)
    return bool(span) and span[1] < span[0]


def time_offs(doc):
    """What it costs in ERPNext's unit (1 = three hours), or None."""
    mins = minutes(doc)
    return None if mins is None else round(mins / (HOURS_PER_TIME_OFF * 60), 3)


def is_whole_day(doc) -> bool:
    """The employee is away all day: no check-in or check-out expected."""
    return not doc.get("half_day") and minutes(doc) is None


def duration(mins) -> str:
    h, m = divmod(int(mins), 60)
    return (f"{h} h" if h else "") + (" " if h and m else "") + (f"{m} min" if m else "")


def checkin_end_hour(end_hour, leaves):
    """The hour check-in closes on a day with approved time-off: whoever is off
    until noon must still be able to check in when they arrive."""
    for leave in leaves or ():
        span = _span(leave)
        if span and span[0] < end_hour * 60 <= span[1]:
            end_hour = max(end_hour, span[1] // 60 + 1)
    return end_hour
