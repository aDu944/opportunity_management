"""
What the app may change for the signed-in person: their own notifications,
profile fields and photo, and nobody else's.

    python3 opportunity_management/opportunity_management/tests/test_my_record_pure.py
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
LOOKUPS = []


class Employee(dict):
    name = "HR-EMP-1"
    saved = None

    def set(self, field, value):
        self[field] = value

    def save(self, ignore_permissions=False):
        self.saved = ignore_permissions
        return self


ME = Employee()


def _get_value(doctype, filters, field):
    LOOKUPS.append((doctype, filters))
    return ME.name


def _throw(message, *_a):
    raise ValueError(message)


frappe._ = lambda text: text
frappe.throw = _throw
frappe.get_doc = lambda *a: ME
frappe.request = types.SimpleNamespace(files={})
frappe.db = types.SimpleNamespace(
    delete=lambda doctype, filters: DELETED.append((doctype, filters)), get_value=_get_value)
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


class TestMyProfile(unittest.TestCase):
    def setUp(self):
        ME.clear()
        LOOKUPS.clear()

    def test_saves_only_what_was_sent_on_the_callers_own_record(self):
        people.update_my_profile(cell_number=" 0770 ", personal_email="")
        self.assertEqual(LOOKUPS, [("Employee", {"user_id": "me@example.com", "status": "Active"})])
        self.assertEqual(dict(ME), {"cell_number": "0770", "personal_email": None})
        self.assertTrue(ME.saved)

    def test_salary_and_role_fields_are_not_accepted(self):
        with self.assertRaises(TypeError):
            people.update_my_profile(designation="Manager")

    def test_photo_type_comes_from_the_bytes(self):
        self.assertEqual(people.photo_extension(b"\xff\xd8\xff\xe0abc"), "jpg")
        self.assertEqual(people.photo_extension(b"\x89PNG\r\n\x1a\n..."), "png")
        self.assertIsNone(people.photo_extension(b"<svg onload=alert(1)>"))
        self.assertIsNone(people.photo_extension(b""))

    def test_a_missing_photo_is_refused(self):
        with self.assertRaises(ValueError):
            people.set_my_photo()

    def test_only_post_can_change_anything(self):
        for name in ("update_my_profile", "set_my_photo"):
            self.assertEqual(ALLOWED_METHODS[name], ["POST"])


if __name__ == "__main__":
    unittest.main()
