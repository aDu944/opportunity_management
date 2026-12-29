"""
Deleting a notification must only ever touch the caller's own row.

    python3 opportunity_management/opportunity_management/tests/test_delete_notification_pure.py
"""

import importlib
import os
import sys
import types
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, _ROOT)

DELETED = []
ALLOWED_METHODS = {}


def _whitelist(methods=None, **_kw):
    def mark(fn):
        ALLOWED_METHODS[fn.__name__] = methods
        return fn
    return mark


frappe = types.ModuleType("frappe")
frappe.whitelist = _whitelist
frappe.session = types.SimpleNamespace(user="me@example.com")
frappe.db = types.SimpleNamespace(delete=lambda doctype, filters: DELETED.append((doctype, filters)))
sys.modules["frappe"] = frappe
people = importlib.import_module("opportunity_management.opportunity_management.api_people")


class TestDeleteNotification(unittest.TestCase):
    def setUp(self):
        DELETED.clear()

    def test_only_the_callers_own_row(self):
        people.delete_notification("abc123")
        self.assertEqual(DELETED, [("Notification Log", {"name": "abc123", "for_user": "me@example.com"})])

    def test_a_filter_sent_as_the_name_stays_plain_text(self):
        people.delete_notification(["!=", ""])
        self.assertIsInstance(DELETED[0][1]["name"], str)

    def test_a_link_cannot_delete(self):
        self.assertEqual(ALLOWED_METHODS["delete_notification"], ["POST"])


if __name__ == "__main__":
    unittest.main()
