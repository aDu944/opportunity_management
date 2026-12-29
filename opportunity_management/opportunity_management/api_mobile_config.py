"""What the app reads at start-up: rules, layout, feature switches, roles.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe


def _is_system_manager() -> bool:
    return "System Manager" in set(frappe.get_roles(frappe.session.user))


def _resolve_bottom_nav_layout(s) -> str:
    """Flatten the Bottom Nav Tabs tables into the comma-separated string
    the app already consumes.

    Resolution order, per calling user:
      1. the System Manager table, if the caller holds that role and the
         table has rows — lets admins carry different shortcuts from
         regular employees;
      2. the default table;
      3. the legacy free-text `bottom_nav_layout`, so sites configured
         before the tables existed keep working untouched.

    Returning the same `bottom_nav_layout` key means no app change is
    needed — the client keeps parsing one string and applying its own
    role/module filtering on top.
    """
    def _flatten(rows):
        out = []
        for r in (rows or []):
            key = (r.get("tab") if hasattr(r, "get") else getattr(r, "tab", None)) or ""
            key = key.strip()
            if key and key not in out:  # ignore blanks and accidental repeats
                out.append(key)
        return ",".join(out)

    try:
        if _is_system_manager():
            admin = _flatten(s.get("bottom_nav_tabs_system_manager"))
            if admin:
                return admin
        default = _flatten(s.get("bottom_nav_tabs"))
        if default:
            return default
    except Exception:
        # Tables not migrated yet — fall through to the legacy field.
        pass

    return s.get("bottom_nav_layout") or "home,attendance,more"


@frappe.whitelist(allow_guest=True)
def get_mobile_config():
    """
    Return the runtime configuration for the mobile app.

    Allows administrators to control feature visibility, force-update
    minimum version, maintenance mode, banners, business rules, and
    branding without shipping a new build.

    Marked allow_guest so the app can fetch this BEFORE login (to know
    whether to show the maintenance / update screen).
    """
    try:
        s = frappe.get_single("ESS Mobile Settings")
    except Exception:
        # Doctype not migrated yet — return safe defaults so the app behaves normally.
        return _default_mobile_config()

    def _i(k, default=0):
        v = s.get(k)
        try:
            return int(v) if v not in (None, "") else default
        except (TypeError, ValueError):
            return default

    def _f(k, default=0.0):
        v = s.get(k)
        try:
            return float(v) if v not in (None, "") else default
        except (TypeError, ValueError):
            return default

    cfg = {
        "app": {
            "min_app_version": s.get("min_app_version") or "1.0.0",
            "ios_update_url": (s.get("ios_update_url") or "").strip(),
            "android_update_url": (s.get("android_update_url") or "").strip(),
            "force_update_message_en": s.get("force_update_message_en") or "Please update ALKHORA ESS to the latest version to continue.",
            "force_update_message_ar": s.get("force_update_message_ar") or "يرجى تحديث تطبيق الخورة لأحدث إصدار للمتابعة.",
            "maintenance_mode": _i("maintenance_mode"),
            "maintenance_message_en": s.get("maintenance_message_en") or "",
            "maintenance_message_ar": s.get("maintenance_message_ar") or "",
            "announcement_banner_en": s.get("announcement_banner_en") or "",
            "announcement_banner_ar": s.get("announcement_banner_ar") or "",
            "welcome_message_en": s.get("welcome_message_en") or "",
            "welcome_message_ar": s.get("welcome_message_ar") or "",
        },

        # Backwards-compatible top-level mirrors (older app versions read here)
        "min_app_version": s.get("min_app_version") or "1.0.0",
        "force_update_message_en": s.get("force_update_message_en") or "",
        "force_update_message_ar": s.get("force_update_message_ar") or "",
        "maintenance_mode": _i("maintenance_mode"),
        "maintenance_message_en": s.get("maintenance_message_en") or "",
        "maintenance_message_ar": s.get("maintenance_message_ar") or "",
        "announcement_banner_en": s.get("announcement_banner_en") or "",
        "announcement_banner_ar": s.get("announcement_banner_ar") or "",

        "modules": {
            "bank_balances": _i("enable_bank_balances", 1),
            "send_notification": _i("enable_send_notification", 1),
            "expenses": _i("enable_expenses", 1),
            "holidays": _i("enable_holidays", 1),
            "announcements": _i("enable_announcements", 1),
            "notifications": _i("enable_notifications", 1),
            "approvals": _i("enable_approvals", 1),
            "geofence_reminders": _i("enable_geofence_reminders", 1),
            "attendance_history_view": _i("enable_attendance_history_view", 1),
            "whatsapp_inbox": _i("enable_whatsapp_inbox", 0),
            "messenger_inbox": _messenger_inbox_enabled(),
        },

        "security": {
            "allow_biometric_login": _i("allow_biometric_login", 1),
            "allow_remember_me": _i("allow_remember_me", 1),
            "session_timeout_minutes": _i("session_timeout_minutes", 0),
            "min_password_length": _i("min_password_length", 8),
            "block_jailbroken_devices": _i("block_jailbroken_devices", 0),
            "screenshot_blur": _i("screenshot_blur", 1),
        },

        "rules": {
            "checkin_window_start_hour": _i("checkin_window_start_hour", 9),
            "checkin_window_end_hour": _i("checkin_window_end_hour", 10),
            "expected_checkin_hour": _i("expected_checkin_hour", 9),
            "late_checkin_threshold_minutes": _i("late_checkin_threshold_minutes", 15),
            "late_checkin_cutoff_hour": _i("late_checkin_cutoff_hour", 12),
            "default_leave_type_for_late_checkin": s.get("default_leave_type_for_late_checkin") or "",
            "auto_checkout_hour": _i("auto_checkout_hour", 0),
            "early_checkout_warning_hour": _i("early_checkout_warning_hour", 0),
            "early_checkout_warning_before_time": (s.get("early_checkout_warning_before_time") or "").strip(),
            "working_days": s.get("working_days") or "Sun,Mon,Tue,Wed,Thu",
            "min_break_minutes_between_in_out": _i("min_break_minutes_between_in_out", 1),
            "outside_zone_allowed": _i("outside_zone_allowed", 1),
            "require_geofence": _i("require_geofence", 0),
            "default_geofence_radius_m": _i("default_geofence_radius_m", 100),
        },

        "leave": {
            "allowed_leave_types": s.get("allowed_leave_types") or "",
            "min_notice_days_for_annual_leave": _i("min_notice_days_for_annual_leave", 0),
            "max_consecutive_leave_days": _i("max_consecutive_leave_days", 0),
            "allow_self_cancel_leave": _i("allow_self_cancel_leave", 1),
            "allow_attach_medical_certificate": _i("allow_attach_medical_certificate", 1),
        },

        "expenses": {
            "max_expense_amount_per_claim": _f("max_expense_amount_per_claim", 0),
            "max_attachments_per_expense": _i("max_attachments_per_expense", 5),
            "max_attachment_size_mb": _i("max_attachment_size_mb", 10),
            "require_receipt_for_amounts_above": _f("require_receipt_for_amounts_above", 0),
            "default_currency": s.get("default_currency") or "IQD",
        },

        "notifications": {
            "quiet_hours_start": s.get("notif_quiet_hours_start") or "",
            "quiet_hours_end": s.get("notif_quiet_hours_end") or "",
            "sound_override": s.get("notif_sound_override") or "",
            "daily_checkin_reminder_time": s.get("daily_checkin_reminder_time") or "",
            "enable_payslip_notification": _i("enable_payslip_notification", 1),
            "enable_announcement_push": _i("enable_announcement_push", 1),
        },

        "branding": {
            "primary_color_hex": s.get("primary_color_hex") or "#1565C0",
            "support_email": s.get("support_email") or "hr@alkhora.com",
            "support_phone_number": s.get("support_phone_number") or "",
            "support_whatsapp_number": s.get("support_whatsapp_number") or "",
            "feedback_url": s.get("feedback_url") or "",
            "home_quick_links": s.get("home_quick_links") or "",
        },

        "layout": {
            "default_tab": s.get("default_tab") or "home",
            "bottom_nav_layout": _resolve_bottom_nav_layout(s),
            "default_language": s.get("default_language") or "",
            "allowed_languages": s.get("allowed_languages") or "en,ar",
            "date_format_override": s.get("date_format_override") or "",
            "clock_format_24h": _i("clock_format_24h", 0),
        },

        "telemetry": {
            "enable_crash_reporting": _i("enable_crash_reporting", 1),
            "enable_analytics": _i("enable_analytics", 0),
            "verbose_logging_for_user_ids": s.get("verbose_logging_for_user_ids") or "",
        },
    }
    _apply_shift_rules(cfg)
    return cfg


def _apply_shift_rules(cfg):
    """A signed-in employee on an afternoon shift gets their shift's check-in
    window and expected time in `rules` - the app hides Check in outside
    `checkin_window_*` and judges lateness from `expected_checkin_hour`. The
    app caches this config per login, so it is safe to vary it by user."""
    from opportunity_management.opportunity_management.shift_window import (
        employee_afternoon_window, employee_for_user,
    )
    from opportunity_management.opportunity_management.leave_application_override import approved_time_off
    from opportunity_management.opportunity_management.time_off_pure import checkin_end_hour
    rules = cfg.get("rules")
    if not isinstance(rules, dict):
        return
    employee = employee_for_user(frappe.session.user)
    w = employee_afternoon_window(employee, company_end_hour=rules.get("checkin_window_end_hour"))
    if not w:
        # Off until noon today: Check in must still be there on arrival.
        end_hour = rules.get("checkin_window_end_hour")
        if employee and end_hour:
            later = checkin_end_hour(end_hour, approved_time_off(employee, frappe.utils.today()))
            if later != end_hour:
                rules["checkin_window_end_hour"] = rules["late_checkin_cutoff_hour"] = later
        return
    rules["checkin_window_start_hour"] = w["open_hour"]
    rules["checkin_window_end_hour"] = w["end_hour"]
    rules["expected_checkin_hour"] = w["start_hour"]
    rules["late_checkin_cutoff_hour"] = w["end_hour"]


def _messenger_inbox_enabled():
    """1 when Messenger Settings `enabled` is ticked (0 before it exists)."""
    try:
        return 1 if int(frappe.db.get_single_value("Messenger Settings", "enabled") or 0) else 0
    except Exception:
        return 0


def _default_mobile_config():
    return {
        "min_app_version": "1.0.0",
        "force_update_message_en": "",
        "force_update_message_ar": "",
        "maintenance_mode": 0,
        "maintenance_message_en": "",
        "maintenance_message_ar": "",
        "announcement_banner_en": "",
        "announcement_banner_ar": "",
        "app": {
            "min_app_version": "1.0.0",
            "ios_update_url": "",
            "android_update_url": "",
            "force_update_message_en": "",
            "force_update_message_ar": "",
            "maintenance_mode": 0,
            "maintenance_message_en": "",
            "maintenance_message_ar": "",
            "announcement_banner_en": "",
            "announcement_banner_ar": "",
            "welcome_message_en": "",
            "welcome_message_ar": "",
        },
        "modules": {
            "bank_balances": 1, "send_notification": 1, "expenses": 1,
            "holidays": 1, "announcements": 1, "notifications": 1,
            "approvals": 1, "geofence_reminders": 1,
            "attendance_history_view": 1,
            "whatsapp_inbox": 0,
            "messenger_inbox": 0,
        },
        "security": {
            "allow_biometric_login": 1, "allow_remember_me": 1,
            "session_timeout_minutes": 0, "min_password_length": 8,
            "block_jailbroken_devices": 0, "screenshot_blur": 1,
        },
        "rules": {
            "checkin_window_start_hour": 9,
            "checkin_window_end_hour": 10,
            "expected_checkin_hour": 9,
            "late_checkin_threshold_minutes": 15,
            "default_leave_type_for_late_checkin": "",
            "auto_checkout_hour": 0,
            "early_checkout_warning_hour": 0,
            "early_checkout_warning_before_time": "",
            "working_days": "Sun,Mon,Tue,Wed,Thu",
            "min_break_minutes_between_in_out": 1,
            "outside_zone_allowed": 1,
            "require_geofence": 0,
            "default_geofence_radius_m": 100,
        },
        "leave": {
            "allowed_leave_types": "",
            "min_notice_days_for_annual_leave": 0,
            "max_consecutive_leave_days": 0,
            "allow_self_cancel_leave": 1,
            "allow_attach_medical_certificate": 1,
        },
        "expenses": {
            "max_expense_amount_per_claim": 0.0,
            "max_attachments_per_expense": 5,
            "max_attachment_size_mb": 10,
            "require_receipt_for_amounts_above": 0.0,
            "default_currency": "IQD",
        },
        "notifications": {
            "quiet_hours_start": "",
            "quiet_hours_end": "",
            "sound_override": "",
            "daily_checkin_reminder_time": "",
            "enable_payslip_notification": 1,
            "enable_announcement_push": 1,
        },
        "branding": {
            "primary_color_hex": "#1565C0",
            "support_email": "hr@alkhora.com",
            "support_phone_number": "",
            "support_whatsapp_number": "",
            "feedback_url": "",
            "home_quick_links": "",
        },
        "layout": {
            "default_tab": "home",
            "bottom_nav_layout": "home,attendance,more",
            "default_language": "",
            "allowed_languages": "en,ar",
            "date_format_override": "",
            "clock_format_24h": 0,
        },
        "telemetry": {
            "enable_crash_reporting": 1,
            "enable_analytics": 0,
            "verbose_logging_for_user_ids": "",
        },
    }


@frappe.whitelist()
def get_my_roles():
    """
    Return the list of roles assigned to the currently authenticated user.

    Frappe's built-in `frappe.get_roles` is not whitelisted for the HTTP API
    when the caller is a non-admin (System Manager / Desk User), so the
    mobile app needs this thin wrapper. Only returns the calling user's
    own roles — never anyone else's.
    """
    if frappe.session.user == "Guest":
        return []
    return frappe.get_roles(frappe.session.user)
