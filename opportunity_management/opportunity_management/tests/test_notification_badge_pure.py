"""
The app-icon badge has one meaning: new since the list was last opened.

    python3 opportunity_management/opportunity_management/tests/test_notification_badge_pure.py
"""

import importlib
import os
import sys
import types
import unittest
from datetime import datetime, timedelta

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, _ROOT)

NOW = datetime(2026, 12, 30, 12, 0)
DEFAULTS, COUNTED = {}, []


def _whitelist(methods=None, **_kw):
    return lambda fn: fn


def _count(doctype, filters):
    COUNTED.append((doctype, filters))
    return 4


frappe = types.ModuleType("frappe")
frappe.whitelist = _whitelist
frappe.session = types.SimpleNamespace(user="me@example.com")
frappe.defaults = types.SimpleNamespace(
    set_user_default=lambda key, value, user: DEFAULTS.__setitem__((user, key), value))
frappe.db = types.SimpleNamespace(
    get_value=lambda doctype, f, field: DEFAULTS.get((f["parent"], f["defkey"])), count=_count)
utils = types.ModuleType("frappe.utils")
utils.get_datetime = datetime.fromisoformat
utils.now_datetime = lambda: NOW
frappe.utils = utils
sys.modules["frappe"], sys.modules["frappe.utils"] = frappe, utils
B = importlib.import_module("opportunity_management.opportunity_management.notification_badge")


class TestBadge(unittest.TestCase):
    def setUp(self):
        DEFAULTS.clear()
        COUNTED.clear()

    def test_never_opened_counts_one_week_only(self):
        self.assertEqual(B.get_notification_badge(), {"count": 4})
        self.assertEqual(COUNTED, [("Notification Log", {
            "for_user": "me@example.com", "read": 0, "creation": [">", NOW - timedelta(days=7)]})])

    def test_opening_the_list_starts_again_from_now(self):
        self.assertEqual(B.mark_notifications_seen(), {"count": 0})
        B.unseen_count("me@example.com")
        self.assertEqual(COUNTED[0][1]["creation"], [">", NOW])

    def test_one_persons_look_does_not_clear_anothers(self):
        B.mark_notifications_seen()
        B.unseen_count("other@example.com")
        self.assertEqual(COUNTED[0][1]["creation"], [">", NOW - timedelta(days=7)])

    def test_a_long_absence_is_still_capped_at_a_week(self):
        self.assertEqual(B.counted_from(NOW - timedelta(days=90), NOW), NOW - timedelta(days=7))


if __name__ == "__main__":
    unittest.main()
