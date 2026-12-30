"""
The `api.<name>` addresses that phones, hooks.py, email links and queued jobs
use. Removing or renaming one breaks installed apps, so the list is written out
here on purpose.

    python3 opportunity_management/opportunity_management/tests/test_api_facade_pure.py
"""

import importlib
import os
import re
import sys
import types
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, _ROOT)
PKG = "opportunity_management.opportunity_management"
MODULES = (PKG + ".api_", PKG + ".notification_badge")

ENDPOINTS = """
act_on_leave close_opportunity_todo create_offline_checkin delete_leave_application
delete_notification update_my_profile set_my_photo
get_notification_badge mark_notifications_seen
get_account_ledger get_available_teams get_bank_balances get_employee_directory
get_expense_categories get_kpi_by_employee get_kpi_by_team
get_my_fcm_token get_my_opportunities get_my_punch_locations get_my_roles
get_notification_picker_meta get_opportunities_dashboard get_opportunity_details
get_opportunity_kpi get_opportunity_lost_reasons get_team_opportunities
get_todays_leave_status mark_notifications_as_read notify_outside_zone_checkin
register_fcm_token send_admin_notification set_opportunity_status
submit_late_checkin_leave submit_missed_checkin_leave
""".split()
# Signed links in emails; the app reads its settings before login.
GUEST = ["approve_leave_via_email", "get_mobile_config"]
JOBS = ["auto_checkout_pending_employees", "process_scheduled_broadcasts", "send_daily_checkin_reminders"]


def _load_api():
    whitelisted, guests = [], []

    def whitelist(allow_guest=False, **_kw):
        def mark(fn):
            whitelisted.append(fn)
            if allow_guest:
                guests.append(fn)
            return fn
        return mark

    class Stub(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return lambda *a, **k: None

    frappe = Stub("frappe")
    frappe.__path__ = []
    frappe.whitelist = whitelist
    frappe._ = lambda s, *a: s
    sys.modules["frappe"] = frappe
    for sub in ("utils", "utils.file_manager", "model", "model.document", "utils.background_jobs"):
        mod = Stub("frappe." + sub)
        mod.__path__ = []
        sys.modules["frappe." + sub] = mod
    sys.modules.setdefault("requests", Stub("requests"))
    return importlib.import_module(PKG + ".api"), whitelisted, guests


API, WHITELISTED, GUESTS = _load_api()


class TestFacade(unittest.TestCase):
    def test_every_endpoint_is_reachable_and_whitelisted(self):
        # Frappe compares the function object found at the path with the ones
        # it marked, so the re-export must be the same object.
        for name in ENDPOINTS + GUEST:
            self.assertIn(getattr(API, name), WHITELISTED, name)

    def test_nothing_extra_is_open_to_guests(self):
        self.assertEqual({f.__name__ for f in GUESTS if f.__module__.startswith(MODULES)}, set(GUEST))

    def test_no_whitelisted_function_is_missing_from_the_list(self):
        names = {f.__name__ for f in WHITELISTED if f.__module__.startswith(MODULES)}
        self.assertEqual(names, set(ENDPOINTS + GUEST))

    def test_scheduled_jobs_resolve(self):
        with open(os.path.join(_ROOT, "opportunity_management", "hooks.py"), encoding="utf-8") as fh:
            hooked = set(re.findall(re.escape(PKG) + r"\.api\.(\w+)", fh.read()))
        self.assertEqual(hooked, set(JOBS))
        for name in JOBS:
            self.assertTrue(callable(getattr(API, name)), name)


if __name__ == "__main__":
    unittest.main()
