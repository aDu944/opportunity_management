"""My Opportunities, a member's list, and one Opportunity's details.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe.utils import nowdate, getdate, date_diff, cint

from opportunity_management.opportunity_management import notification_utils, shop_requests
from opportunity_management.opportunity_management.api_opportunity_base import (
    _apply_status_display,
    _get_assigned_user_ids,
    _get_assignment_map,
    _get_party_display_name,
)


@frappe.whitelist()
def get_my_opportunities(user=None, include_completed=False, search=None, include_shop=0):
    """
    Get opportunity tasks for the current user.

    Args:
        user: Optional - user email (defaults to current user)
        include_completed: Boolean - if True, show only completed opportunities (Closed/Lost/Converted)
                                     if False, show only open opportunities
        include_shop: 1 to list the ALKHORA shop's requests assigned to the user too (shop_requests.py),
                      marked is_shop. Off by default: a caller must know a shop row opens no Opportunity here.

    Returns a list of opportunities with their assignments and closing dates.
    """
    # HTTP query params arrive as strings — "0" is truthy in Python, so coerce
    # to int before any truthiness check. Without this, /Open/ tab always
    # shows completed opportunities because "0" evaluates as True.
    include_completed = bool(cint(include_completed))
    if not user:
        user = frappe.session.user

    # Debug: Log current user
    frappe.logger().info(f"get_my_opportunities called for user: {user}")

    # Always return the caller's personal assignments — the mobile hub has
    # a separate "Team" tab that hits get_team_opportunities* for the
    # manager view. Previously this auto-routed Sales Managers to the team
    # view, which made every team opportunity show up under their "Mine"
    # tab (including ones assigned to their direct reports).
    rows = get_personal_opportunities(user, include_completed, search=search)
    if cint(include_shop):
        shop_rows = _apply_status_display(shop_requests.personal_rows(user, include_completed, search=search))
        rows = shop_requests.merge(rows, shop_rows, include_completed)
    return rows


def get_personal_opportunities(user, include_completed=False, search=None):
    """
    Get personal opportunity tasks for a user.

    Batched-query version. Previously did one frappe.get_doc + two
    frappe.db.exists per opportunity (N+1 pattern) which produced hundreds
    of DB round-trips per call. Now:
      1. One get_all for opportunities (all fields we need).
      2. One _get_assignment_map for every assignment across all opps.
      3. One get_all on Quotation for the has_quotation/has_draft flags.
      4. One get_all on Opportunity Item for items belonging to the opps.
    Then everything else is in-memory. Response time dropped from
    seconds-per-load into the low-hundreds-of-ms range.
    """
    # HTTP query params come through as strings; coerce so "0" is False.
    include_completed = bool(cint(include_completed))
    # "Quotation" status = a Quotation has been raised → work is done from the
    # opportunity holder's perspective; treated as completed alongside the
    # explicit terminal statuses.
    completed_statuses = ["Closed", "Lost", "Converted", "Quotation"]
    status_filter = None if include_completed else ["not in", completed_statuses]
    opp_filters = {"status": status_filter} if status_filter else {}

    # (1) One query — fetch every field we'd otherwise pull via get_doc.
    # When a search term is provided, match it (case-insensitive substring)
    # across identity + customer + tender fields via OR-filters. The base
    # status filter still applies as AND.
    get_all_kwargs = dict(
        filters=opp_filters,
        fields=[
            "name", "status", "owner", "creation",
            "party_name", "expected_closing",
            "custom_tender_no", "custom_tender_title",
            "source", "opportunity_type",
        ],
    )
    if search and str(search).strip():
        q = f"%{str(search).strip()}%"
        get_all_kwargs["or_filters"] = [
            ["name", "like", q],
            ["party_name", "like", q],
            ["custom_tender_no", "like", q],
            ["custom_tender_title", "like", q],
        ]
    opps = frappe.get_all("Opportunity", **get_all_kwargs)
    if not opps:
        return []

    opp_names = [o.name for o in opps]

    # (2) One query — assignments for every opp at once.
    assignment_map = _get_assignment_map(opp_names)

    # (3) One query — pull all non-cancelled Quotations for these opps.
    #     Aggregate to per-opp {has_quotation, has_draft}.
    quotes = frappe.get_all(
        "Quotation",
        filters={"opportunity": ["in", opp_names], "docstatus": ["!=", 2]},
        fields=["opportunity", "docstatus"],
    )
    quotation_flags = {}  # opp_name -> {"has_quotation": bool, "has_draft": bool}
    for q in quotes:
        flags = quotation_flags.setdefault(
            q["opportunity"], {"has_quotation": False, "has_draft": False}
        )
        flags["has_quotation"] = True
        if q["docstatus"] == 0:
            flags["has_draft"] = True

    # (4) One query — items for every opp.
    item_rows = frappe.get_all(
        "Opportunity Item",
        filters={
            "parent": ["in", opp_names],
            "parenttype": "Opportunity",
        },
        fields=["parent", "item_code", "item_name", "qty", "uom", "description"],
        order_by="parent, idx",
    )
    items_by_opp = {}
    for r in item_rows:
        items_by_opp.setdefault(r["parent"], []).append({
            "item_code": r["item_code"],
            "item_name": r["item_name"],
            "qty": r["qty"],
            "uom": r["uom"],
            "description": r["description"],
        })

    opportunities = []
    today = getdate(nowdate())

    for opp in opps:
        assigned_users = assignment_map.get(opp.name) or set()
        # If someone is on the hook via custom_responsible_party, filter
        # STRICTLY to that list — the creator should NOT keep seeing an
        # opportunity in their "Mine" tab once they've handed it off.
        # Fall back to the creator only when no responsible party is set
        # (otherwise the opportunity would fall off everyone's radar).
        if assigned_users:
            if user not in assigned_users:
                continue
        else:
            if opp.owner != user:
                continue

        q_flags = quotation_flags.get(opp.name, {"has_quotation": False, "has_draft": False})
        has_quotation = q_flags["has_quotation"]
        has_draft_quotation = q_flags["has_draft"]

        if include_completed:
            if opp.status not in completed_statuses and not has_quotation:
                continue
        else:
            if has_quotation:
                continue

        closing_date = getdate(opp.expected_closing) if opp.expected_closing else None
        days_remaining = date_diff(closing_date, today) if closing_date else None

        if include_completed:
            urgency = "completed"
        elif days_remaining is None:
            # Undated: distinct from overdue — these need a decision made,
            # not a deadline chased. Sorted FIRST in the list.
            urgency = "no_closing_date"
        elif has_quotation:
            urgency = "low"
        elif days_remaining < 0:
            urgency = "overdue"
        elif days_remaining == 0:
            urgency = "due_today"
        elif days_remaining == 1:
            urgency = "critical"
        elif days_remaining <= 3:
            urgency = "high"
        elif days_remaining <= 7:
            urgency = "medium"
        else:
            urgency = "low"

        status_color = "gray" if days_remaining is None else ("red" if days_remaining < 0 else ("red" if days_remaining == 0 else ("orange" if days_remaining <= 3 else ("yellow" if days_remaining <= 7 else "green"))))
        status_label = "No closing date" if days_remaining is None else (f"Overdue by {abs(days_remaining)} days" if days_remaining < 0 else ("Due today" if days_remaining == 0 else f"{days_remaining} days remaining"))

        opportunities.append({
            "todo_name": None,
            "opportunity": opp.name,
            "opportunity_name": opp.name,
            "customer": opp.party_name,
            "party_name": opp.party_name,
            "tender_no": opp.custom_tender_no,
            "tender_title": opp.custom_tender_title,
            "closing_date": opp.expected_closing,
            "expected_closing": opp.expected_closing,
            "days_remaining": days_remaining,
            "urgency": urgency,
            "items": items_by_opp.get(opp.name, []),
            "status": opp.status,
            "has_quotation": bool(has_quotation),
            "has_draft_quotation": bool(has_draft_quotation),
            "status_color": status_color,
            "status_label": status_label,
            "opportunity_status": opp.status,
            "priority": None,
            "assigned_by": opp.owner,
            "assigned_date": opp.creation,
            "source": opp.source,
            "opportunity_type": opp.opportunity_type,
        })

    if include_completed:
        # Completed tab: closest completion first (most recent expected
        # closing at the top). Undated rows sink to the bottom. Coerce
        # everything to `datetime.date` so the sort never mixes types
        # (Frappe returns dates as `date` objects; a string fallback
        # would throw TypeError on compare).
        from datetime import date
        def _completed_key(x):
            cd = x.get("closing_date") or x.get("expected_closing")
            if not cd:
                return date(1, 1, 1)
            if isinstance(cd, date):
                return cd
            try:
                return getdate(cd)
            except Exception:
                return date(1, 1, 1)
        opportunities.sort(key=_completed_key, reverse=True)
    else:
        # Open tab: three-group order per user spec.
        #   1. Undated (no_closing_date) — decision needed
        #   2. On-track (due_today → low) — nearest closing first
        #   3. Overdue — least overdue first
        _urgency_rank = {
            "no_closing_date": 0,
            "due_today": 1, "critical": 2, "high": 3, "medium": 4, "low": 5,
            "overdue": 6,
            "completed": 7,
            "unknown": 8,
        }

        def _sort_key(x):
            rank = _urgency_rank.get(x.get("urgency"), 99)
            dr = x["days_remaining"]
            if x.get("urgency") == "overdue" and dr is not None:
                secondary = -dr
            else:
                secondary = dr if dr is not None else 9999
            return (rank, secondary)

        opportunities.sort(key=_sort_key)

    return _apply_status_display(opportunities)


def get_team_opportunities_for_user(user, include_completed=False):
    """
    Get team opportunities for a manager user.
    """
    include_completed = bool(cint(include_completed))
    # Get user's department
    employee_dept = frappe.db.get_value(
        "Employee",
        {"user_id": user, "status": "Active"},
        "department"
    )

    if not employee_dept:
        # If no department, fall back to personal opportunities
        return get_personal_opportunities(user, include_completed)

    # Group by opportunity and filter by department
    opp_map = {}
    today = getdate(nowdate())

    # "Quotation" status counts as completed alongside Closed / Lost / Converted.
    completed_statuses = ["Closed", "Lost", "Converted", "Quotation"]
    status_filter = ["in", completed_statuses] if include_completed else ["not in", completed_statuses]
    opps = frappe.get_all(
        "Opportunity",
        filters={"status": status_filter},
        fields=["name"]
    )

    for row in opps:
        opp = frappe.get_doc("Opportunity", row.name)

        assigned_in_dept = False
        assigned_users = _get_assigned_user_ids(opp)
        if not assigned_users:
            continue
        for assigned_user in assigned_users:
            engineer_dept = frappe.db.get_value(
                "Employee",
                {"user_id": assigned_user, "status": "Active"},
                "department"
            )
            if engineer_dept == employee_dept:
                assigned_in_dept = True
                break

        if not assigned_in_dept:
            continue

        has_quotation = frappe.db.exists("Quotation", {
            "opportunity": opp.name,
            "docstatus": ["!=", 2]
        })
        has_draft_quotation = frappe.db.exists("Quotation", {
            "opportunity": opp.name,
            "docstatus": 0
        })

        closing_date = getdate(opp.expected_closing) if opp.expected_closing else None
        days_remaining = date_diff(closing_date, today) if closing_date else None

        if include_completed:
            urgency = "completed"
        elif days_remaining is None:
            urgency = "overdue"
        elif has_quotation:
            urgency = "low"
        elif days_remaining < 0:
            urgency = "overdue"
        elif days_remaining == 0:
            urgency = "due_today"
        elif days_remaining == 1:
            urgency = "critical"
        elif days_remaining <= 3:
            urgency = "high"
        elif days_remaining <= 7:
            urgency = "medium"
        else:
            urgency = "low"

        items = []
        if opp.get("items"):
            for item in opp.items:
                items.append({
                    "item_code": item.item_code,
                    "item_name": item.item_name,
                    "qty": item.qty,
                    "uom": item.uom,
                    "description": item.description
                })

        opp_map[opp.name] = {
            "opportunity": opp.name,
            "customer": opp.party_name,
            "closing_date": opp.expected_closing,
            "days_remaining": days_remaining,
            "urgency": urgency,
            "items": items,
            "status": opp.status,
            "has_quotation": bool(has_quotation),
            "has_draft_quotation": bool(has_draft_quotation),
            "status_color": "gray" if days_remaining is None else ("red" if days_remaining < 0 else ("red" if days_remaining == 0 else ("orange" if days_remaining <= 3 else ("yellow" if days_remaining <= 7 else "green")))),
            "status_label": "No closing date" if days_remaining is None else (f"Overdue by {abs(days_remaining)} days" if days_remaining < 0 else ("Due today" if days_remaining == 0 else f"{days_remaining} days remaining")),
            "opportunity_status": opp.status,
            "source": opp.source,
            "opportunity_type": opp.opportunity_type,
            "assigned_users": list(assigned_users),
            "todo_names": []
        }

    # Convert to list and sort
    opportunities = list(opp_map.values())
    if include_completed:
        # Completed tab: closest completion first (most recent expected
        # closing at the top). Undated rows sink to the bottom. Coerce
        # everything to `datetime.date` so the sort never mixes types
        # (Frappe returns dates as `date` objects; a string fallback
        # would throw TypeError on compare).
        from datetime import date
        def _completed_key(x):
            cd = x.get("closing_date") or x.get("expected_closing")
            if not cd:
                return date(1, 1, 1)
            if isinstance(cd, date):
                return cd
            try:
                return getdate(cd)
            except Exception:
                return date(1, 1, 1)
        opportunities.sort(key=_completed_key, reverse=True)
    else:
        # Open tab: three-group order per user spec.
        #   1. Undated (no_closing_date) — decision needed
        #   2. On-track (due_today → low) — nearest closing first
        #   3. Overdue — least overdue first
        _urgency_rank = {
            "no_closing_date": 0,
            "due_today": 1, "critical": 2, "high": 3, "medium": 4, "low": 5,
            "overdue": 6,
            "completed": 7,
            "unknown": 8,
        }

        def _sort_key(x):
            rank = _urgency_rank.get(x.get("urgency"), 99)
            dr = x["days_remaining"]
            if x.get("urgency") == "overdue" and dr is not None:
                secondary = -dr
            else:
                secondary = dr if dr is not None else 9999
            return (rank, secondary)

        opportunities.sort(key=_sort_key)

    return _apply_status_display(opportunities)


@frappe.whitelist()
def get_opportunity_details(opportunity_name):
    """Get detailed information about an opportunity for the dashboard."""
    opp = frappe.get_doc("Opportunity", opportunity_name)

    # Get items
    items = []
    if opp.get("items"):
        for item in opp.items:
            items.append({
                "item_code": item.item_code,
                "item_name": item.item_name,
                "qty": item.qty,
                "uom": item.uom,
                "description": item.description
            })

    # Get assigned parties
    engineers = []
    parties = notification_utils._get_opportunity_party_rows(opp)
    for party in parties:
        engineers.append({
            "engineer": party,
            "name": _get_party_display_name(party)
        })

    return {
        "name": opp.name,
        "party_name": opp.party_name,
        "status": opp.status,
        "expected_closing": opp.expected_closing,
        "source": opp.source,
        "opportunity_type": opp.opportunity_type,
        "items": items,
        "engineers": engineers,
        "contact_person": opp.contact_person,
        "contact_email": opp.contact_email,
    }
