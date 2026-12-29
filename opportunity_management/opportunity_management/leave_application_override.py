"""
HRMS's Leave Application with Time-Off charged by the hour (time_off_pure).
Every other leave type goes through HRMS untouched.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt
from hrms.hr.doctype.leave_application import leave_application as hrms_leave

from opportunity_management.opportunity_management import time_off_pure as T


class LeaveApplication(hrms_leave.LeaveApplication):
    def validate_balance_leaves(self):
        """HRMS's own check with the hours in place of whole days."""
        if self.is_new() and T.ends_before_it_starts(self):
            frappe.throw(_("The end time must be after the start time."))
        cost = T.time_offs(self)
        if cost is None:
            return super().validate_balance_leaves()
        if hrms_leave.get_number_of_leave_days(self.employee, self.leave_type, self.from_date, self.to_date) <= 0:
            frappe.throw(_("This day is a holiday. You need not apply for leave."))
        self.total_leave_days = cost
        if self.status == "Rejected" or hrms_leave.is_lwp(self.leave_type):
            return
        precision = cint(frappe.db.get_single_value("System Settings", "float_precision")) or 2
        balance = hrms_leave.get_leave_balance_on(
            self.employee, self.leave_type, self.from_date, self.to_date,
            consider_all_leaves_in_the_allocation_period=True, for_consumption=True,
            leave_application=None if self.is_new() else self.name,
        )
        left = flt(balance.get("leave_balance_for_consumption"), precision)
        if not left or left < flt(cost, precision):
            self.show_insufficient_balance_message(left)

    def update_attendance(self):
        """An hour or two off is still a working day: its attendance comes from
        the check-ins, not from the leave."""
        if T.minutes(self) is None:
            super().update_attendance()


def approved_time_off(employee, day):
    """Approved Time-Off rows of `employee` on `day` ([] on any error: this
    runs inside a check-in and the app's start-up call)."""
    try:
        return frappe.get_all("Leave Application", filters={
            "employee": employee, "leave_type": T.TIME_OFF_LEAVE, "status": "Approved",
            "docstatus": 1, "from_date": day, "to_date": day,
        }, fields=["leave_type", "from_date", "to_date", "custom_from_time", "custom_to_time"])
    except Exception:
        return []


@frappe.whitelist()
def recharge_time_off(dry_run=1):
    """Charge already approved Time-Off by the hour: corrects the days on the
    leave and on its ledger entry. Attendance is left alone. System Manager
    only; returns [{leave, employee, time, was, now}]."""
    frappe.only_for("System Manager")
    changed = []
    for row in frappe.get_all("Leave Application", filters={
        "leave_type": T.TIME_OFF_LEAVE, "docstatus": 1, "status": "Approved",
    }, fields=["name", "employee_name", "leave_type", "from_date", "to_date",
               "custom_from_time", "custom_to_time", "total_leave_days"], order_by="from_date"):
        cost = T.time_offs(row)
        if cost is None or abs(cost - flt(row.total_leave_days)) < 0.001:
            continue
        entries = frappe.get_all("Leave Ledger Entry", filters={
            "transaction_type": "Leave Application", "transaction_name": row.name, "docstatus": 1,
        }, pluck="name")
        if len(entries) != 1:  # split over two allocations: not ours to guess
            continue
        changed.append({"leave": row.name, "employee": row.employee_name, "date": str(row.from_date),
                        "time": T.duration(T.minutes(row)), "was": flt(row.total_leave_days), "now": cost})
        if not cint(dry_run):
            frappe.db.set_value("Leave Application", row.name, "total_leave_days", cost, update_modified=False)
            frappe.db.set_value("Leave Ledger Entry", entries[0], "leaves", -cost, update_modified=False)
    if not cint(dry_run):
        frappe.db.commit()
    return changed
