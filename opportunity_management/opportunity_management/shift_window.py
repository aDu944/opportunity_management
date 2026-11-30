"""
Check-in window for staff whose shift starts after the company window.

ESS Mobile Settings has ONE check-in window for everybody
(`checkin_window_start_hour`..`checkin_window_end_hour`, 5 AM-12 PM on the live
site). ess_hooks rejects an IN outside it and the app hides its Check in
button outside it. That locked out anyone on an afternoon shift: Hassan
(Accounts) works 2-4 PM and had no check-in since 5 Aug 2026, while auto
attendance marked him Absent every day (found 2026-11-29).

An "afternoon shift" here is an HRMS Shift Type whose start is at or after the
company window's end hour. For such an employee the window becomes
(shift start - begin_check_in_before_shift_start_time) .. shift end, and the
expected (late) time is the shift start. Everyone else keeps the company
window untouched, so this cannot loosen the 12 PM cut-off for morning staff.

`frappe` is imported lazily so `afternoon_window` loads bench-free in
`tests/test_shift_window_pure.py`. The DB helpers never raise: they run inside
a doc hook, a guest-callable config endpoint and scheduler jobs.
"""


def _minutes(value):
    """Minutes past midnight from a time / timedelta / 'HH:MM[:SS]' string."""
    if value is None:
        return None
    if hasattr(value, "total_seconds"):
        return int(value.total_seconds() // 60)
    if hasattr(value, "hour"):
        return value.hour * 60 + value.minute
    parts = str(value).split(":")
    return int(parts[0]) * 60 + int(parts[1] if len(parts) > 1 else 0)


def afternoon_window(start, end, before_minutes, company_end_hour):
    """None for a shift that starts before the company window closes; else
    {"start_hour", "start_minute", "open_hour", "end_hour"} where the punch
    window is open_hour <= hour < end_hour (whole hours, as the app reads it)."""
    s, e = _minutes(start), _minutes(end)
    if s is None or e is None or not company_end_hour or company_end_hour <= 0:
        return None
    if s < company_end_hour * 60:
        return None
    open_min = max(0, s - int(before_minutes or 0))
    end_hour = e // 60 + (1 if e % 60 else 0)
    if end_hour <= s // 60:          # overnight or zero-length: leave it alone
        return None
    return {
        "start_hour": s // 60,
        "start_minute": s % 60,
        "open_hour": open_min // 60,
        "end_hour": end_hour,
    }


def _company_end_hour():
    import frappe
    try:
        return int(frappe.db.get_single_value("ESS Mobile Settings", "checkin_window_end_hour") or 0)
    except Exception:
        return 0


def shift_type_for(employee, on_date):
    """The Shift Type in force for `employee` on `on_date`: an active submitted
    Shift Assignment covering the date, else the employee's default shift."""
    import frappe
    row = frappe.db.sql(
        """SELECT shift_type FROM `tabShift Assignment`
           WHERE employee = %s AND docstatus = 1 AND status = 'Active'
             AND start_date <= %s AND (end_date IS NULL OR end_date >= %s)
           ORDER BY start_date DESC LIMIT 1""",
        (employee, on_date, on_date),
    )
    if row:
        return row[0][0]
    return frappe.db.get_value("Employee", employee, "default_shift")


def employee_afternoon_window(employee, on_date=None, company_end_hour=None):
    """afternoon_window() for this employee's shift on `on_date` (today by
    default), or None - including on any error."""
    import frappe
    try:
        if not employee:
            return None
        on_date = on_date or frappe.utils.today()
        shift = shift_type_for(employee, on_date)
        if not shift:
            return None
        st = frappe.db.get_value(
            "Shift Type", shift,
            ["start_time", "end_time", "begin_check_in_before_shift_start_time"], as_dict=True)
        if not st:
            return None
        if company_end_hour is None:
            company_end_hour = _company_end_hour()
        w = afternoon_window(st.start_time, st.end_time,
                             st.begin_check_in_before_shift_start_time, company_end_hour)
        if w:
            w["shift"] = shift
        return w
    except Exception:
        return None


def employee_for_user(user):
    import frappe
    if not user or user == "Guest":
        return None
    try:
        return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
    except Exception:
        return None
