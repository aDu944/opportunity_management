"""Check-in: allowed places, offline punches, late and missed check-ins.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe import _

from opportunity_management.opportunity_management import checkin_exempt
from opportunity_management.opportunity_management.api_leave import _decide_leave
from opportunity_management.opportunity_management.late_checkin_pure import PREFIX as LATE_CHECKIN, may_file_for


@frappe.whitelist()
def get_my_punch_locations():
    """Return the allowed check-in geolocations for the logged-in user.

    Uses `frappe.session.user` to resolve the Employee, then reads the
    Employee.custom_allowed_punch_location child table and hydrates each
    row with its Punch Geolocation coords/radius/names.

    Rationale: hitting /api/resource/Employee/<id> as a regular Employee
    strips the `custom_allowed_punch_location` child rows (v15+ REST
    filters children by child-DocType read perm), and hitting
    /api/resource/Employee Punch Location?filters=[["parent","=",X]] throws
    frappe.PermissionError via check_parent_permission. This endpoint
    sidesteps both by scoping to the caller and joining directly.
    """
    user = frappe.session.user
    employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if not employee:
        return {"locations": []}

    child_rows = frappe.get_all(
        "Employee Punch Location",
        filters={"parent": employee, "parenttype": "Employee"},
        fields=["punch_geolocation"],
        limit_page_length=200,
        ignore_permissions=True,
    )
    geo_ids = [r["punch_geolocation"] for r in child_rows if r.get("punch_geolocation")]
    if not geo_ids:
        return {"locations": []}

    geo_docs = frappe.get_all(
        "Punch Geolocation",
        filters={"name": ["in", geo_ids]},
        fields=[
            "name",
            "location_name",
            "custom_location_name_ar",
            "latitude",
            "longitude",
            "radius",
        ],
        ignore_permissions=True,
    )
    return {"locations": geo_docs}


@frappe.whitelist()
def submit_missed_checkin_leave(user=None):
    """Log today as a missed / late check-in when the caller opens the app
    after the check-in window has closed. Mirrors submit_late_checkin_leave
    but does not require an actual check-in event — the mobile home card
    fires this when the user taps 'Submit late check-in' from the missed
    state, so the timestamp is 'now' (Baghdad time) instead of an event.
    """
    user = user or frappe.session.user
    emp_id = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if not emp_id:
        frappe.throw(_("Employee record not found for {0}").format(user))
    if checkin_exempt.is_exempt_employee(emp_id):
        return {"skipped": "exempt"}

    # Time is now (server-local Baghdad time), shared by the punch and the leave.
    now_dt = frappe.utils.now_datetime()
    checkin = _record_missed_checkin_punch(emp_id, now_dt)
    # Reuse the same server-side path as the auto-late flow.
    result = submit_late_checkin_leave(emp_id, str(now_dt))
    if checkin:
        result = dict(result or {})
        result["checkin"] = checkin
    return result


def _record_missed_checkin_punch(emp_id, now_dt):
    """Record the IN behind a "Submit late check-in" tap while the check-in
    window is still open (see `checkin_window_pure`): app builds before
    1.0.7 showed that button instead of Check in to anyone past 09:15, so
    the leave was filed but the day had no punch. Returns the Employee
    Checkin name, or None when nothing was recorded."""
    from opportunity_management.opportunity_management import checkin_window_pure as W

    try:
        settings = frappe.get_single("ESS Mobile Settings")
        win = W.window(settings.get)
    except Exception:
        win = None
    has_in_today = bool(frappe.db.exists("Employee Checkin", {
        "employee": emp_id,
        "log_type": "IN",
        "time": [">=", now_dt.strftime("%Y-%m-%d 00:00:00")],
    }))
    if not W.record_punch(now_dt.hour, win, has_in_today):
        return None
    doc = frappe.get_doc({
        "doctype": "Employee Checkin",
        "employee": emp_id,
        "log_type": "IN",
        "time": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
    })
    doc.insert(ignore_permissions=True)
    frappe.db.commit()
    return doc.name


@frappe.whitelist()
def create_offline_checkin(employee, log_type, time, latitude=None, longitude=None,
                          accuracy=None, punch_geolocation=None, outside_zone=0,
                          outside_zone_reason=None):
    """See _create_offline_checkin. A rejection is written to Error Log
    ("Offline check-in rejected") before it is re-raised: the app retries a
    queued punch silently, so without this the reason is visible nowhere
    (one phone retried the same refused punch ~100 times a day, Nov 2026).
    """
    try:
        return _create_offline_checkin(employee, log_type, time, latitude, longitude,
                                       accuracy, punch_geolocation, outside_zone,
                                       outside_zone_reason)
    except Exception as e:
        try:
            frappe.db.rollback()
            frappe.log_error(
                title="Offline check-in rejected",
                message=f"user={frappe.session.user} employee={employee} log_type={log_type} "
                        f"time={time} lat={latitude} lon={longitude} outside_zone={outside_zone}\n"
                        f"{type(e).__name__}: {e}",
            )
            frappe.db.commit()
        except Exception:
            pass
        raise


def _create_offline_checkin(employee, log_type, time, latitude=None, longitude=None,
                            accuracy=None, punch_geolocation=None, outside_zone=0,
                            outside_zone_reason=None):
    """Create an Employee Checkin while preserving the supplied [time].

    The default Employee Checkin `time` field has permlevel=1 in HRMS, which
    means the generic /api/resource/Employee Checkin endpoint silently drops
    the value sent by regular employees and replaces it with "Now" — breaking
    offline-sync timestamps. This endpoint uses ignore_permissions=True so the
    supplied time is honored.

    Guards:
    - The supplied time must be in the past and within the last 48 hours.
    - The caller must own the Employee record (Employee.user_id == session
      user), unless they have an HR role.
    - All existing doc_events (notably before_insert window guard) still run.
    """
    from frappe.utils import get_datetime, now_datetime

    # --- Ownership / role check ------------------------------------------------
    owner_user = frappe.db.get_value("Employee", employee, "user_id")
    bypass_roles = {"Administrator", "System Manager", "HR Manager", "HR User"}
    user_roles = set(frappe.get_roles(frappe.session.user) or [])
    if owner_user != frappe.session.user and not (user_roles & bypass_roles):
        frappe.throw("You can only create check-ins for your own employee record.",
                     frappe.PermissionError)

    # --- Time guards -----------------------------------------------------------
    try:
        t = get_datetime(time)
    except Exception:
        frappe.throw("Invalid time format.")
    if not t:
        frappe.throw("Invalid time.")

    now = now_datetime()
    if t > now:
        frappe.throw("Check-in time cannot be in the future.")
    if (now - t).total_seconds() > 48 * 3600:
        frappe.throw("Offline check-in is too old (older than 48 hours).")

    log_type = (log_type or "").upper()
    if log_type not in ("IN", "OUT"):
        frappe.throw("log_type must be IN or OUT.")

    # --- Build geolocation GeoJSON for the doctype's geolocation field ---------
    geolocation = None
    if latitude is not None and longitude is not None:
        try:
            lat_f = float(latitude)
            lon_f = float(longitude)
            import json as _json
            geolocation = _json.dumps({
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "Point", "coordinates": [lon_f, lat_f]},
                }],
            })
        except (TypeError, ValueError):
            pass

    payload = {
        "doctype": "Employee Checkin",
        "employee": employee,
        "log_type": log_type,
        "time": t.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if latitude is not None:
        try: payload["latitude"] = float(latitude)
        except (TypeError, ValueError): pass
    if longitude is not None:
        try: payload["longitude"] = float(longitude)
        except (TypeError, ValueError): pass
    if geolocation:
        payload["geolocation"] = geolocation
    if punch_geolocation:
        payload["custom_punch_geolocation"] = punch_geolocation
    if outside_zone:
        try:
            payload["custom_outside_zone"] = 1 if int(outside_zone) else 0
        except (TypeError, ValueError):
            payload["custom_outside_zone"] = 0
    if outside_zone and outside_zone_reason and str(outside_zone_reason).strip():
        payload["custom_outside_zone_reason"] = str(outside_zone_reason).strip()

    doc = frappe.get_doc(payload)
    # ignore_permissions=True is essential: without it, the permlevel=1
    # restriction on `time` strips the value and Frappe falls back to "Now".
    doc.insert(ignore_permissions=True)
    frappe.db.commit()
    return {
        "name": doc.name,
        "time": str(doc.time),
        "log_type": doc.log_type,
    }


@frappe.whitelist()
def submit_late_checkin_leave(employee, checkin_time=None):
    """Deduct a late check-in from the Time-Off balance, by the minute.

    Files the leave from 09:00 to the check-in time and approves it at once, on
    the day of the check-in (an offline punch can arrive the next day). With no
    balance left ERPNext refuses, nothing is deducted and the status says so.
    Check-in-exempt employees get {"skipped": "exempt"} and no leave.
    """
    if not may_file_for(frappe.db.get_value("Employee", employee, "user_id"),
                        frappe.session.user, frappe.get_roles(frappe.session.user)):
        frappe.throw(_("You can only record your own late check-in."), frappe.PermissionError)
    if checkin_exempt.is_exempt_employee(employee):
        return {"skipped": "exempt"}
    # Default leave type can be overridden via ESS Mobile Settings → Attendance.
    leave_type = "Time-Off Leave - زمنية"
    try:
        s = frappe.get_single("ESS Mobile Settings")
        configured = (s.get("default_leave_type_for_late_checkin") or "").strip()
        if configured:
            leave_type = configured
    except Exception:
        s = None

    # Server-side guard: refuse to create a leave for a check-in that isn't
    # actually late. Older app versions (pre-1.0.6+13) used the wrong anchor
    # and could call this endpoint at any check-in past 9:00. We re-validate
    # here so the leave only gets created when the time really is past the
    # cutoff.
    #
    # The guard runs UNCONDITIONALLY, even when the ESS Mobile Settings
    # single is missing/inaccessible. Previously the whole guard was wrapped
    # in `if s is not None`, so when `get_single` raised (ESS Mobile Settings
    # DocType was removed from the DB at some point without patching this
    # code), the guard was silently skipped and every check-in — including
    # on-time ones like 08:57 — auto-created a "late" leave. Falling back
    # to hardcoded 09:15 keeps behavior sane while HR restores the DocType.
    if s is not None:
        try:
            expected_h = int(s.get("expected_checkin_hour") or 9)
            threshold_m = int(s.get("late_checkin_threshold_minutes") or 15)
        except (TypeError, ValueError):
            expected_h, threshold_m = 9, 15
    else:
        expected_h, threshold_m = 9, 15

    from frappe.utils import get_datetime
    try:
        t = get_datetime(checkin_time) if checkin_time else frappe.utils.now_datetime()
    except Exception:
        t = frappe.utils.now_datetime()

    # Cutoff = today at expected_h:threshold_m (e.g. 09:15:00).
    # Anything at or before this is on-time; only after is "late".
    on_time_minutes = expected_h * 60 + threshold_m
    actual_minutes = t.hour * 60 + t.minute + (1 if t.second > 0 else 0)
    if actual_minutes <= on_time_minutes:
        return {"status": "on_time", "cutoff": f"{expected_h:02d}:{threshold_m:02d}"}

    # Hard stop. Past this hour the day is absent, not late — filing a
    # half-day Time-Off would understate it. The mobile app hides the late
    # check-in button at the same hour and offers Apply for Leave instead,
    # but the rule is enforced here so it holds for any caller.
    try:
        cutoff_h = int((s.get("late_checkin_cutoff_hour") if s else None) or 12)
    except (TypeError, ValueError):
        cutoff_h = 12
    if cutoff_h and t.hour >= cutoff_h:
        return {
            "status": "too_late",
            "cutoff_hour": cutoff_h,
            "message": _(
                "Check-in closed at {0}:00. Today counts as absent \u2014 "
                "please apply for leave instead."
            ).format(f"{cutoff_h:02d}"),
        }

    day = str(t.date())
    # Avoid duplicate: if a leave already exists for that day, skip
    existing = frappe.db.exists("Leave Application", {
        "employee": employee,
        "from_date": day,
        "to_date": day,
        "leave_type": leave_type,
        "docstatus": ["!=", 2],
    })
    if existing:
        return {"status": "already_exists", "leave": existing}

    # The app sends a full datetime; the field is a Time. Store HH:MM:SS so
    # nothing downstream (the HR email among them) sees a date in it.
    try:
        to_time = frappe.utils.get_datetime(checkin_time).strftime("%H:%M:%S") if checkin_time else None
    except Exception:
        to_time = None
    to_time = to_time or frappe.utils.now_datetime().strftime("%H:%M:%S")

    doc = frappe.get_doc({
        "doctype": "Leave Application",
        "employee": employee,
        "leave_type": leave_type,
        "from_date": day,
        "to_date": day,
        "half_day": 1,
        "half_day_date": day,
        "custom_from_time": "09:00:00",
        "custom_to_time": to_time,
        "description": LATE_CHECKIN,
        "status": "Open",
    })
    from hrms.hr.doctype.leave_application.leave_application import InsufficientLeaveBalanceError

    try:
        doc.insert(ignore_permissions=True)
    except InsufficientLeaveBalanceError:
        frappe.clear_messages()
        return {"status": "no_balance"}
    frappe.db.commit()  # if approving fails, HR still has the request
    # Approved by the system, not by the employee whose session this is.
    try:
        _decide_leave(doc.name, "Approved", "Administrator")
    except Exception:
        # Left waiting in HR's approvals rather than lost.
        frappe.db.rollback()
        frappe.log_error(title="Late check-in not deducted",
                         message=f"{doc.name}\n{frappe.get_traceback()}")
        return {"status": "pending", "leave": doc.name}
    return {"status": "deducted", "leave": doc.name}


@frappe.whitelist()
def notify_outside_zone_checkin(employee, location_name=None, checkin_time=None):
    """
    Called by the mobile app when an employee checks in outside any approved zone.
    Sends an FCM push notification to all System Manager users.
    """
    from opportunity_management.opportunity_management.fcm_utils import send_fcm_to_user

    emp_name = frappe.db.get_value("Employee", employee, "employee_name") or employee
    loc_label = location_name or "Unknown Location"
    time_label = checkin_time or frappe.utils.now_datetime().strftime("%H:%M")

    title = "Check-in Outside Zone"
    body = f"{emp_name} checked in outside approved zone ({loc_label}) at {time_label}."

    # Find all active System Manager users
    system_managers = frappe.db.sql("""
        SELECT DISTINCT ur.parent AS user
        FROM `tabHas Role` ur
        INNER JOIN `tabUser` u ON u.name = ur.parent
        WHERE ur.role = 'System Manager'
          AND u.enabled = 1
          AND u.user_type = 'System User'
    """, as_dict=True)

    sent = 0
    for row in system_managers:
        try:
            ok = send_fcm_to_user(row["user"], title, body, data={"type": "outside_zone", "employee": employee})
            if ok:
                sent += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(), "notify_outside_zone_checkin FCM error")

    return {"status": "ok", "notified": sent}
