"""
Time-Off by the hour: one time-off is three hours.

    python3 opportunity_management/opportunity_management/tests/test_time_off_pure.py
"""

import importlib
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
PKG = "opportunity_management.opportunity_management"
T = importlib.import_module(PKG + ".time_off_pure")


def leave(start, end, **kw):
    return dict({"leave_type": T.TIME_OFF_LEAVE, "from_date": "2026-12-30", "to_date": "2026-12-30",
                 "custom_from_time": start, "custom_to_time": end}, **kw)


class TestHours(unittest.TestCase):
    def test_three_hours_is_one(self):
        for start, end, cost in [
            ("09:00:00", "12:00:00", 1), ("14:00:00", "16:00:00", 0.667), ("09:00:00", "10:00:00", 0.333),
            ("09:00:00", "10:30:00", 0.5), ("09:00:00", "09:20:31", 0.111), ("10:00:00", "16:00:00", 2),
        ]:
            self.assertEqual(T.time_offs(leave(start, end)), cost, (start, end))

    def test_every_minute_survives_the_rounding(self):
        for mins in range(1, 421):
            cost = T.time_offs(leave("09:00:00", "{:02d}:{:02d}:00".format(9 + mins // 60, mins % 60)))
            self.assertEqual(round(cost * 180), mins)

    def test_a_year_of_one_hour_requests_fits_the_allowance(self):
        self.assertLessEqual(36 * T.time_offs(leave("09:00:00", "10:00:00")), 12)

    def test_what_is_not_by_the_hour(self):
        self.assertIsNone(T.time_offs(leave(None, None)))
        self.assertIsNone(T.time_offs(leave("18:53:46", "18:53:46")))
        self.assertIsNone(T.time_offs(leave("09:00:00", "10:00:00", leave_type="Casual Leave - اعتيادية")))
        self.assertIsNone(T.time_offs(leave("09:00:00", "10:00:00", to_date="2026-12-31")))
        self.assertTrue(T.ends_before_it_starts(leave("14:00:00", "02:00:00")))

    def test_who_is_away_all_day(self):
        self.assertFalse(T.is_whole_day(leave("09:00:00", "10:00:00")))
        self.assertFalse(T.is_whole_day({"leave_type": "Casual", "half_day": 1}))
        self.assertTrue(T.is_whole_day({"leave_type": "Casual", "half_day": 0}))

    def test_checkin_stays_open_after_a_morning_off(self):
        self.assertEqual(T.checkin_end_hour(12, [leave("09:00:00", "12:00:00")]), 13)
        self.assertEqual(T.checkin_end_hour(12, [leave("09:00:00", "10:00:00")]), 12)
        self.assertEqual(T.checkin_end_hour(12, [leave("14:00:00", "16:00:00")]), 12)
        self.assertEqual(T.checkin_end_hour(12, []), 12)

    def test_duration(self):
        self.assertEqual([T.duration(m) for m in (20, 60, 90)], ["20 min", "1 h", "1 h 30 min"])


class Refused(Exception):
    pass


class TestOverride(unittest.TestCase):
    """The real override class on a stand-in for HRMS."""

    def setUp(self):
        self.balance, self.holiday, calls = 12, False, []
        self.calls = calls

        class Base(dict):
            name, status = "L1", "Open"

            def __getattr__(self, k):
                return self.get(k)

            def is_new(self):
                return True

            def validate_balance_leaves(self):
                calls.append("hrms balance")

            def update_attendance(self):
                calls.append("hrms attendance")

            def show_insufficient_balance_message(self, left):
                raise Refused(left)

        def throw(msg, *_a, **_k):
            raise Refused(msg)

        f = types.ModuleType("frappe")
        f.__path__ = []
        f._ = lambda s: s
        f.throw = throw
        f.whitelist = lambda *a, **k: (lambda fn: fn)
        f.db = types.SimpleNamespace(get_single_value=lambda *a: 2)
        u = types.ModuleType("frappe.utils")
        u.cint, u.flt = int, lambda v, p=None: round(float(v or 0), p) if p else float(v or 0)
        names = "hrms.hr.doctype.leave_application.leave_application".split(".")
        mods = {"frappe": f, "frappe.utils": u}
        for i in range(1, len(names) + 1):
            m = types.ModuleType(".".join(names[:i]))
            m.__path__ = []
            mods[m.__name__] = m
            if i > 1:
                setattr(mods[".".join(names[:i - 1])], names[i - 1], m)
        m.LeaveApplication = Base
        m.is_lwp = lambda _t: 0
        m.get_number_of_leave_days = lambda *a, **k: 0 if self.holiday else 1
        m.get_leave_balance_on = lambda *a, **k: {"leave_balance_for_consumption": self.balance}
        self.saved = {k: sys.modules.get(k) for k in mods}
        sys.modules.update(mods)
        sys.modules.pop(PKG + ".leave_application_override", None)
        self.cls = importlib.import_module(PKG + ".leave_application_override").LeaveApplication

    def tearDown(self):
        for k, v in self.saved.items():
            sys.modules.pop(k, None)
            if v:
                sys.modules[k] = v

    def test_one_hour_costs_a_third_and_leaves_attendance_alone(self):
        doc = self.cls(leave("09:00:00", "10:00:00"))
        doc.validate_balance_leaves()
        doc.update_attendance()
        self.assertEqual((doc.total_leave_days, self.calls), (0.333, []))

    def test_the_last_hour_of_the_year_can_be_taken(self):
        self.balance = 0.333
        self.cls(leave("09:00:00", "10:00:00")).validate_balance_leaves()
        with self.assertRaises(Refused):
            self.cls(leave("09:00:00", "11:00:00")).validate_balance_leaves()
        self.balance = 0.001
        with self.assertRaises(Refused):
            self.cls(leave("09:00:00", "09:20:00")).validate_balance_leaves()

    def test_holiday_and_reversed_times_are_refused(self):
        with self.assertRaises(Refused):
            self.cls(leave("14:00:00", "02:00:00")).validate_balance_leaves()
        self.holiday = True
        with self.assertRaises(Refused):
            self.cls(leave("09:00:00", "10:00:00")).validate_balance_leaves()

    def test_other_leave_goes_through_hrms(self):
        doc = self.cls({"leave_type": "Casual Leave - اعتيادية"})
        doc.validate_balance_leaves()
        doc.update_attendance()
        self.assertEqual(self.calls, ["hrms balance", "hrms attendance"])


if __name__ == "__main__":
    unittest.main()
