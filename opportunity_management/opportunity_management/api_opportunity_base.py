"""Shared by the Opportunity endpoints: how a status is shown, who is assigned.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe

from opportunity_management.opportunity_management import notification_utils


# ── Display-name mapping ─────────────────────────────────────────────────────
# ERPNext's stock Opportunity.status option "Converted" is stored verbatim
# in the DB, but the business-side wording preferred here is "Ordered".
# We rewrite ONLY the outbound "status" field emitted to the mobile API,
# leaving the DB and every filter/logic reference to "Converted" alone —
# no schema change, no data migration needed.
_STATUS_DISPLAY_ALIASES = {
    "Converted": "Won",
}


def _display_status(raw):
    if raw is None:
        return raw
    return _STATUS_DISPLAY_ALIASES.get(raw, raw)


def _apply_status_display(rows):
    """Walk a list of opportunity dicts and rewrite outbound status
    labels. Fields touched: `status` and `opportunity_status` (if present)."""
    for r in rows:
        if "status" in r:
            r["status"] = _display_status(r["status"])
        if "opportunity_status" in r:
            r["opportunity_status"] = _display_status(r["opportunity_status"])
    return rows


def _get_party_display_name(party_name):
    """Resolve display name for Responsible Party/Employee/Shareholder."""
    if not party_name:
        return ""

    if frappe.db.exists("DocType", "Responsible Party") and frappe.db.exists("Responsible Party", party_name):
        return frappe.db.get_value("Responsible Party", party_name, "display_name") or party_name

    if frappe.db.exists("Employee", party_name):
        return frappe.db.get_value("Employee", party_name, "employee_name") or party_name

    if frappe.db.exists("Shareholder", party_name):
        return frappe.db.get_value("Shareholder", party_name, "title") or party_name

    return party_name


def _get_assigned_user_ids(doc):
    users = set()
    if not doc:
        return users

    parties = notification_utils._get_opportunity_party_rows(doc)
    for party in parties:
        info = notification_utils._get_responsible_party_info(party)
        if info.get("user_id"):
            users.add(info.get("user_id"))
    return users


def _get_assignment_map(opportunity_names):
    """Bulk resolve assigned users for opportunities without loading full docs."""
    assignment_map = {name: set() for name in opportunity_names}
    if not opportunity_names:
        return assignment_map

    meta = frappe.get_meta("Opportunity")

    # Cache responsible party resolution
    party_cache = {}

    def _resolve_user_id(party_name):
        if not party_name:
            return None
        if party_name in party_cache:
            return party_cache[party_name]
        info = notification_utils._get_responsible_party_info(party_name)
        user_id = info.get("user_id")
        party_cache[party_name] = user_id
        return user_id

    resp_party_field = meta.get_field("custom_responsible_party")
    if resp_party_field and resp_party_field.options:
        rows = frappe.get_all(
            resp_party_field.options,
            filters={
                "parenttype": "Opportunity",
                "parentfield": "custom_responsible_party",
                "parent": ["in", opportunity_names],
            },
            fields=["parent", "responsible_party"],
        )
        for row in rows:
            user_id = _resolve_user_id(row.responsible_party)
            if user_id:
                assignment_map[row.parent].add(user_id)

    return assignment_map


def _is_user_assigned(user, doc):
    if not doc:
        return False
    assigned = _get_assigned_user_ids(doc)
    # Same rule as get_personal_opportunities: strict responsible-party
    # match when there IS a responsible party; fall back to creator only
    # when the responsible-party list is empty so unassigned opportunities
    # don't drop off everyone's list.
    if assigned:
        return user in assigned
    return doc.owner == user
