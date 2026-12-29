"""
Late check-in → half a day off the Time-Off balance: the real
`api_checkin.submit_late_checkin_leave` against a stand-in for ERPNext.

    python3 opportunity_management/opportunity_management/tests/test_late_checkin_pure.py
"""

import datetime
import importlib
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
PKG = "opportunity_management.opportunity_management"


class PermissionError_(Exception):
    pass


class NoBalance(Exception):
    pass


class World:
    """What the endpoint can see and do."""

    def __init__(self):
        self.user, self.roles = "maher@alkhora.com", ["Employee"]
        self.existing, self.insert_error, self.filed, self.log = None, None, None, []


W = World()


class Doc(dict):
    def insert(self, **_kw):
        if W.insert_error:
            raise W.insert_error
        self.name = "HR-LAP-1"
        W.filed = self


def _throw(msg, exc=Exception, **_kw):
    raise exc(msg)


def _install():
    f = types.ModuleType("frappe")
    f.__path__ = []
    f.whitelist = lambda *a, **k: (lambda fn: fn)
    f._ = lambda s, *a: s
    f.PermissionError = PermissionError_
    f.throw = _throw
    f.session = types.SimpleNamespace(user=None)
    f.get_roles = lambda user=None: W.roles
    f.get_single = lambda _dt: {"late_checkin_cutoff_hour": 0}
    f.get_doc = lambda d: Doc(d)
    f.clear_messages = lambda: W.log.append("cleared")
    f.log_error = lambda **k: W.log.append("logged")
    f.get_traceback = lambda: ""
    f.db = types.SimpleNamespace(
        get_value=lambda *a, **k: "maher@alkhora.com",
        exists=lambda _dt, flt: W.existing,
        commit=lambda: W.log.append("commit"), rollback=lambda: W.log.append("rollback"),
    )
    u = types.ModuleType("frappe.utils")
    u.get_datetime = lambda s: datetime.datetime.fromisoformat(str(s))
    u.now_datetime = lambda: datetime.datetime(2026, 12, 30, 10, 0)
    u.nowdate = u.getdate = u.date_diff = u.flt = u.cint = None
    f.utils = u
    sys.modules.update({"frappe": f, "frappe.utils": u})
    path = "hrms.hr.doctype.leave_application.leave_application".split(".")
    for i in range(1, len(path) + 1):
        m = types.ModuleType(".".join(path[:i]))
        m.__path__ = []
        sys.modules[m.__name__] = m
    m.InsufficientLeaveBalanceError = NoBalance
    return f


FRAPPE = _install()
A = importlib.import_module(PKG + ".api_checkin")
L = importlib.import_module(PKG + ".late_checkin_pure")
A.checkin_exempt.is_exempt_employee = lambda _e: False


class TestLateCheckin(unittest.TestCase):
    def setUp(self):
        global W
        W = World()
        self.decided = []
        A._decide_leave = lambda *a: self.decided.append(a)

    def late(self, at="2026-12-30 09:20:00"):
        FRAPPE.session.user = W.user
        return A.submit_late_checkin_leave("HR-EMP-00003", at)

    def test_files_half_a_day_and_approves_it(self):
        self.assertEqual(self.late(), {"status": "deducted", "leave": "HR-LAP-1"})
        self.assertEqual((W.filed["half_day"], W.filed["status"], W.filed["custom_to_time"]), (1, "Open", "09:20:00"))
        self.assertEqual(self.decided, [("HR-LAP-1", "Approved", "Administrator")])
        self.assertTrue(L.is_late_checkin_leave(W.filed))

    def test_an_offline_punch_is_charged_to_its_own_day(self):
        self.late("2026-12-29 09:40:00")
        self.assertEqual({W.filed[k] for k in ("from_date", "to_date", "half_day_date")}, {"2026-12-29"})

    def test_on_time_too_late_and_already_filed_deduct_nothing(self):
        self.assertEqual(self.late("2026-12-30 09:15:00")["status"], "on_time")
        self.assertEqual(self.late("2026-12-30 12:00:00")["status"], "too_late")
        W.existing = "HR-LAP-0"
        self.assertEqual(self.late()["status"], "already_exists")
        self.assertEqual((W.filed, self.decided), (None, []))

    def test_no_balance_left(self):
        W.insert_error = NoBalance()
        self.assertEqual(self.late(), {"status": "no_balance"})
        self.assertEqual(self.decided, [])

    def test_a_failed_approval_stays_with_hr(self):
        def boom(*_a):
            raise RuntimeError("x")
        A._decide_leave = boom
        self.assertEqual(self.late(), {"status": "pending", "leave": "HR-LAP-1"})
        self.assertEqual(W.log, ["commit", "rollback", "logged"])

    def test_nobody_can_charge_a_colleague(self):
        W.user = "someone@alkhora.com"
        with self.assertRaises(PermissionError_):
            self.late()
        W.roles = ["HR User"]
        self.assertEqual(self.late()["status"], "deducted")

    def test_an_ordinary_request_is_not_a_late_checkin(self):
        self.assertFalse(L.is_late_checkin_leave({"description": "family matter"}))
        self.assertFalse(L.is_late_checkin_leave({"description": None}))


if __name__ == "__main__":
    unittest.main()
