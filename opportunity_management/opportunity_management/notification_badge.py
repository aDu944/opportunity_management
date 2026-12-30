"""
The one number on the app icon, the Home tile and the menu.

It counts notifications that arrived since the person last opened the
Notifications screen (and are still unread), never older than a week. Before
30 Dec 2026 three counts wrote to the same badge: every unread row ever
(2,314 for one manager), the app's own count capped at 200, and the pushes
stored on the phone, so the number jumped with whichever wrote last.

Pushes (`fcm_utils`) and the app (`get_notification_badge`) both ask here.
"""

from datetime import timedelta

import frappe
from frappe.utils import get_datetime, now_datetime

LOG = "Notification Log"
SEEN_KEY = "ess_notifications_seen_at"  # a per-user default, no schema change
MAX_AGE_DAYS = 7


def counted_from(seen_at, now):
    """Only rows after this moment count. Pure."""
    week_ago = now - timedelta(days=MAX_AGE_DAYS)
    return max(seen_at, week_ago) if seen_at else week_ago


def unseen_count(user) -> int:
    seen = frappe.db.get_value("DefaultValue", {"parent": user, "defkey": SEEN_KEY}, "defvalue")
    start = counted_from(get_datetime(seen) if seen else None, now_datetime())
    return int(frappe.db.count(LOG, {"for_user": user, "read": 0, "creation": [">", start]}))


@frappe.whitelist()
def get_notification_badge():
    return {"count": unseen_count(frappe.session.user)}


@frappe.whitelist(methods=["POST"])
def mark_notifications_seen():
    """The person is looking at the list: the badge starts again from zero.
    The rows stay unread until each one is opened."""
    frappe.defaults.set_user_default(SEEN_KEY, str(now_datetime()), frappe.session.user)
    return {"count": 0}
