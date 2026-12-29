"""Scheduled: the daily check-in reminder and the automatic check-out.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe

from opportunity_management.opportunity_management import checkin_exempt


def send_daily_checkin_reminders():
    """
    Scheduler hook (every 5 minutes) — sends a check-in reminder push to all
    active employees who haven't checked in yet today.

    Reads `daily_checkin_reminder_time` and `working_days` from
    ESS Mobile Settings. Only fires once per day, only on working days, and
    only within a 5-minute window after the configured time.
    """
    try:
        s = frappe.get_single("ESS Mobile Settings")
    except Exception:
        return

    reminder_time = (s.get("daily_checkin_reminder_time") or "").strip()
    if not reminder_time or ":" not in reminder_time:
        return

    # Working days check (Frappe weekday: Mon=0..Sun=6)
    working_days = {d.strip() for d in (s.get("working_days") or "Sun,Mon,Tue,Wed,Thu").split(",") if d.strip()}
    day_map = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}
    now = frappe.utils.now_datetime()
    if day_map[now.weekday()] not in working_days:
        return

    # Parse target HH:MM and require we're 0–5 minutes past it
    try:
        target_h, target_m = (int(x) for x in reminder_time.split(":"))
    except (TypeError, ValueError):
        return
    target = now.replace(hour=target_h, minute=target_m, second=0, microsecond=0)
    delta = (now - target).total_seconds()
    if delta < 0 or delta > 300:
        return

    # Idempotency — only one dispatch per day
    today_str = now.strftime("%Y-%m-%d")
    last_sent = frappe.db.get_global("ess_last_daily_reminder_date")
    if last_sent == today_str:
        return

    # Mark sent BEFORE the work so a slow run can't double-fire
    frappe.db.set_global("ess_last_daily_reminder_date", today_str)
    frappe.db.commit()

    today = frappe.utils.today()
    rows = frappe.db.sql(
        """
        SELECT e.name AS employee, e.employee_name, e.user_id, e.custom_fcm_token AS token
        FROM `tabEmployee` e
        WHERE e.status = 'Active'
          AND e.custom_fcm_token IS NOT NULL
          AND e.custom_fcm_token != ''
          AND NOT EXISTS (
              SELECT 1 FROM `tabEmployee Checkin` c
              WHERE c.employee = e.name
                AND DATE(c.time) = %s
                AND c.log_type = 'IN'
          )
        """ + checkin_exempt.exempt_filter_sql(),
        (today,),
        as_dict=True,
    )

    title = "Check-in Reminder"
    body = "Don't forget to check in for today. تذكّر تسجيل دخولك اليوم."

    from opportunity_management.opportunity_management.fcm_utils import send_fcm
    sent = 0
    for r in rows:
        try:
            ok = send_fcm(
                r["token"],
                title=title,
                body=body,
                data={"type": "daily_reminder"},
            )
            if ok:
                sent += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(), "send_daily_checkin_reminders")

    return {"sent": sent, "skipped_already_in": "ok", "candidates": len(rows)}


def auto_checkout_pending_employees():
    """
    Scheduler hook (every 5 minutes) — at the configured auto_checkout_hour
    on a working day, force-create an OUT Employee Checkin for every employee
    who has an open IN today but no matching OUT.

    Uses a date-stamped global flag to fire at most once per day.
    """
    try:
        s = frappe.get_single("ESS Mobile Settings")
    except Exception:
        return

    hour = int(s.get("auto_checkout_hour") or 0)
    if hour <= 0:
        return  # disabled

    # Working-day filter
    working_days = {d.strip() for d in (s.get("working_days") or "Sun,Mon,Tue,Wed,Thu").split(",") if d.strip()}
    day_map = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}
    now = frappe.utils.now_datetime()
    if day_map[now.weekday()] not in working_days:
        return

    # Fire only within 5 min after the configured hour
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    delta = (now - target).total_seconds()
    if delta < 0 or delta > 300:
        return

    today_str = now.strftime("%Y-%m-%d")
    last = frappe.db.get_global("ess_last_auto_checkout_date")
    if last == today_str:
        return
    frappe.db.set_global("ess_last_auto_checkout_date", today_str)
    frappe.db.commit()

    today = frappe.utils.today()
    rows = frappe.db.sql(
        """
        SELECT DISTINCT e.name AS employee
        FROM `tabEmployee` e
        WHERE e.status = 'Active'
          AND EXISTS (
              SELECT 1 FROM `tabEmployee Checkin` c
              WHERE c.employee = e.name
                AND DATE(c.time) = %s
                AND c.log_type = 'IN'
          )
          AND NOT EXISTS (
              SELECT 1 FROM `tabEmployee Checkin` c
              WHERE c.employee = e.name
                AND DATE(c.time) = %s
                AND c.log_type = 'OUT'
                AND c.time > (
                    SELECT MAX(c2.time) FROM `tabEmployee Checkin` c2
                    WHERE c2.employee = e.name
                      AND DATE(c2.time) = %s
                      AND c2.log_type = 'IN'
                )
          )
        """ + checkin_exempt.exempt_filter_sql(),  # exempt staff aren't clocked out
        (today, today, today),
        as_dict=True,
    )

    created = 0
    for r in rows:
        try:
            doc = frappe.get_doc({
                "doctype": "Employee Checkin",
                "employee": r["employee"],
                "log_type": "OUT",
                "time": frappe.utils.now_datetime(),
                "custom_outside_zone": 0,
            })
            doc.insert(ignore_permissions=True)
            created += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(), "auto_checkout_pending_employees")
    frappe.db.commit()
    return {"force_checked_out": created}
