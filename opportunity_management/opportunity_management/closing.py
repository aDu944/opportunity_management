"""An Opportunity's closing time, beside its closing date (Ahmed, 2026-12-17).

Tenders close at an hour, not just on a day (WQ2 15:00, PetroChina 16:00, HFY 14:00),
and "closes today" means little at 15:30. Opportunity.custom_closing_time holds it, in
Baghdad time like every portal shows it. Tender Hub fills it for the tenders it links;
anyone can type it on the form. Every email that prints the closing date prints the
time after it through closing_text().
"""

import re

import frappe
from frappe.utils import format_date

# Roles Tender Hub's service user (tender-bot) carries; also who may set it by API.
ALLOWED_ROLES = ("System Manager", "O&G Manager", "Management")


def clock(value) -> str:
    """'3:00 PM' from a Time value ("15:00:00", a timedelta, "15:00"), or "" for none.

    00:00 counts as none: portals use midnight as "no time given" (WQ2's start time is
    always 00:00:00), and no tender here closes at midnight."""
    m = re.search(r"(\d{1,2}):(\d{2})", str(value or ""))
    if not m:
        return ""
    hour, minute = int(m.group(1)) % 24, m.group(2)
    if hour == 0 and minute == "00":
        return ""
    return f"{hour % 12 or 12}:{minute} {'AM' if hour < 12 else 'PM'}"


def closing_text(date_value, time_value=None, date_fmt="dd/MM/yyyy", sep=" · ") -> str:
    """'20/12/2026 · 3:00 PM', or the date alone when no time is known."""
    if not date_value:
        return ""
    text = format_date(date_value, date_fmt)
    t = clock(time_value)
    return f"{text}{sep}{t}" if t else text


@frappe.whitelist()
def set_closing_time(opportunity, closing_time):
    """Tender Hub: write the portal's closing time onto a linked Opportunity.

    A plain column write - no save, so no hooks or notifications run for what is a
    detail copied from the portal."""
    frappe.only_for(ALLOWED_ROLES)
    if not re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", str(closing_time or "")):
        frappe.throw("closing_time must look like 15:00 or 15:00:00")
    frappe.db.set_value("Opportunity", opportunity, "custom_closing_time", closing_time,
                        update_modified=False)
    return {"ok": True}
