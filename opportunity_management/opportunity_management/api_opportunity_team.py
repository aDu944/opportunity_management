"""Team Opportunities and the member cards.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe.utils import nowdate, getdate, date_diff, cint

from opportunity_management.opportunity_management import shop_requests
from opportunity_management.opportunity_management.api_opportunity_base import (
    _apply_status_display,
    _get_assignment_map,
)


@frappe.whitelist()
def get_team_opportunities(team=None, include_completed=False, search=None, include_shop=0):
    """
    The team's opportunities (see _company_team_opportunities), and with include_shop=1 the ALKHORA shop's
    requests assigned to anyone in the team (shop_requests.py), marked is_shop.
    """
    include_completed = bool(cint(include_completed))
    if not team:
        team = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "department")
    result = _company_team_opportunities(team, include_completed, search)
    if cint(include_shop):
        shop_rows = _apply_status_display(shop_requests.team_rows(team, include_completed, search=search))
        result["opportunities"] = shop_requests.merge(result["opportunities"], shop_rows, include_completed)
        result["employee_stats"] = shop_requests.add_to_employee_stats(result["employee_stats"], team)
    return result


def _company_team_opportunities(team=None, include_completed=False, search=None):
    """
    Get opportunities for a team with their assignees.

    Args:
        team: Optional - filter by specific team (department)
              If not provided, defaults to current user's department
        include_completed: Boolean - if True, show only completed opportunities (Closed/Lost/Converted)
                                     if False, show only open opportunities

    Returns:
        List of opportunities with assignee details
    """
    # HTTP query params come through as strings; coerce so "0" is False.
    include_completed = bool(cint(include_completed))
    # If no team specified, get current user's department
    if not team:
        current_user = frappe.session.user
        employee_dept = frappe.db.get_value(
            "Employee",
            {"user_id": current_user, "status": "Active"},
            "department"
        )
        if employee_dept:
            team = employee_dept

    # Group by opportunity
    opp_map = {}
    today = getdate(nowdate())

    # "Quotation" status counts as completed alongside Closed / Lost / Converted.
    completed_statuses = ["Closed", "Lost", "Converted", "Quotation"]
    status_filter = None if include_completed else ["not in", completed_statuses]
    opp_filters = {"status": status_filter} if status_filter else {}

    # Search — match against identity + customer + tender fields via OR.
    get_all_kwargs = dict(
        filters=opp_filters,
        fields=["name", "party_name", "expected_closing", "creation", "status",
                "owner", "custom_tender_no", "custom_tender_title"],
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
        return {"opportunities": [], "employee_stats": []}

    opp_names = [o.name for o in opps]
    assignment_map = _get_assignment_map(opp_names)

    assigned_users_set = set()
    for row in opps:
        assigned_users = assignment_map.get(row.name) or set()
        if not assigned_users:
            continue
        assigned_users_set.update(assigned_users)

    user_map = {u.name: (u.full_name or u.name) for u in frappe.get_all(
        "User",
        filters={"name": ["in", list(assigned_users_set)]} if assigned_users_set else {},
        fields=["name", "full_name"]
    )}

    employee_dept_map = {e.user_id: e.department for e in frappe.get_all(
        "Employee",
        filters={"user_id": ["in", list(assigned_users_set)], "status": "Active"} if assigned_users_set else {},
        fields=["user_id", "department"]
    )}

    quotations = frappe.get_all(
        "Quotation",
        filters={"opportunity": ["in", opp_names], "docstatus": ["!=", 2]},
        fields=["name", "opportunity", "docstatus", "modified"]
    )
    quotation_opps = {q.opportunity for q in quotations}
    draft_quotation_opps = {q.opportunity for q in quotations if q.docstatus == 0}
    quotation_name_map = {}
    for q in quotations:
        current = quotation_name_map.get(q.opportunity)
        if not current or (q.modified and q.modified > current["modified"]):
            quotation_name_map[q.opportunity] = {"name": q.name, "modified": q.modified}

    for row in opps:
        assigned_users = assignment_map.get(row.name) or set()
        if not assigned_users:
            continue

        # Build assignee list with departments
        assignees = []
        assigned_departments = set()
        for user in assigned_users:
            employee_name = user_map.get(user, user)
            department = employee_dept_map.get(user)
            if department:
                assigned_departments.add(department)

            assignees.append({
                "user": user,
                "employee": employee_name,
                "department": department
            })

        # Filter by team if specified (skip filtering for "All Teams")
        if team and team != "All Teams":
            if team not in assigned_departments:
                continue

        has_quotation = row.name in quotation_opps
        has_draft_quotation = row.name in draft_quotation_opps

        if include_completed:
            if row.status not in completed_statuses and not has_quotation:
                continue
        else:
            if has_quotation:
                continue

        closing_date = getdate(row.expected_closing) if row.expected_closing else None
        days_remaining = date_diff(closing_date, today) if closing_date else None

        if include_completed:
            urgency = "completed"
        elif days_remaining is None:
            # Undated: distinct from overdue — these need a decision made,
            # not a deadline chased. Sorted FIRST in the team view.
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

        # Card color for the mobile UI. Same mapping as
        # get_personal_opportunities so team + mine cards look identical.
        if days_remaining is None:
            status_color = "gray"
        elif days_remaining < 0 or days_remaining == 0:
            status_color = "red"
        elif days_remaining <= 3:
            status_color = "orange"
        elif days_remaining <= 7:
            status_color = "yellow"
        else:
            status_color = "green"

        opp_map[row.name] = {
            "opportunity": row.name,
            "name": row.name,
            "customer": row.party_name,
            "tender_no": row.custom_tender_no,
            "tender_title": row.custom_tender_title,
            "closing_date": str(row.expected_closing) if row.expected_closing else None,
            # `assigned_date` mirrors the personal endpoint's shape and
            # is used by the dashboard aggregator to bucket the weekly
            # trend and compute avg-days-to-close. Both were reading
            # zero on team scope because this field was missing.
            "assigned_date": str(row.creation) if row.creation else None,
            "creation": str(row.creation) if row.creation else None,
            "opportunity_status": row.status,
            "days_remaining": days_remaining,
            "urgency": urgency,
            "status_color": status_color,
            "status": row.status,
            "has_quotation": has_quotation,
            "has_draft_quotation": has_draft_quotation,
            "quotation_name": quotation_name_map.get(row.name, {}).get("name"),
            "assignees": assignees
        }

    # Convert to list and sort.
    # Order (per user's spec for the team view):
    #   1. Undated — "not closed yet" (no deadline set → needs a decision)
    #   2. Open, closing date still ahead — sorted by nearest first
    #   3. Overdue — sorted by least-overdue first (nearest to today at top)
    opportunities = list(opp_map.values())

    if include_completed:
        # Completed tab: most recent expected closing first.
        def _completed_key(x):
            cd = x.get("closing_date") or x.get("expected_closing")
            return cd or "0000-00-00"
        opportunities.sort(key=_completed_key, reverse=True)
    else:
        urgency_order = {
            "no_closing_date": 0,
            "due_today": 1, "critical": 2, "high": 3, "medium": 4, "low": 5,
            "overdue": 6,
            "unknown": 7,
        }

        def _sort_key(x):
            rank = urgency_order.get(x["urgency"], 99)
            dr = x["days_remaining"]
            # Inside the overdue bucket, least-overdue (closest to zero)
            # at the top of the section.
            if x["urgency"] == "overdue" and dr is not None:
                secondary = -dr
            else:
                secondary = dr if dr is not None else 9999
            return (rank, secondary)

        opportunities.sort(key=_sort_key)

    # Get employee statistics for the selected team
    employee_stats = get_employee_opportunity_stats(team)

    return {
        "opportunities": _apply_status_display(opportunities),
        "employee_stats": employee_stats,
    }


def get_employee_opportunity_stats(team=None):
    """
    Get statistics for employees in a team showing their open opportunity counts.

    Args:
        team: Optional - filter by specific team (department)
              If "All Teams" or None, show all employees with opportunities

    Returns:
        List of employees with their opportunity counts
    """
    # Count non-overdue opportunities per user
    user_counts = {}
    today = getdate(nowdate())

    opps = frappe.get_all(
        "Opportunity",
        filters={"status": ["not in", ["Closed", "Lost", "Converted"]]},
        fields=["name", "expected_closing", "owner"]
    )

    if not opps:
        return []

    opp_names = [o.name for o in opps]
    assignment_map = _get_assignment_map(opp_names)

    for opp in opps:
        if not opp.expected_closing:
            continue
        if getdate(opp.expected_closing) < today:
            continue

        assigned_users = assignment_map.get(opp.name) or set()
        if not assigned_users:
            continue

        for user in assigned_users:
            user_counts[user] = user_counts.get(user, 0) + 1

    # Get employee details and filter by team if specified
    employees = []
    for user_email, count in user_counts.items():
        # Get user details
        user_doc = frappe.get_doc("User", user_email)
        employee_name = user_doc.full_name or user_email

        # Get employee department
        department = None
        employee = frappe.db.get_value("Employee", {"user_id": user_email}, "name")
        if employee:
            emp_doc = frappe.get_doc("Employee", employee)
            department = getattr(emp_doc, "department", None)

        # Filter by team if specified (skip for "All Teams")
        if team and team != "All Teams" and department != team:
            continue

        employees.append({
            "user": user_email,
            "employee_name": employee_name,
            "department": department,
            "open_opportunities": count
        })

    # Sort by opportunity count (highest first)
    employees.sort(key=lambda x: x["open_opportunities"], reverse=True)

    return employees


@frappe.whitelist()
def get_available_teams():
    """
    Get list of all available teams (departments) that have opportunities assigned.

    Returns:
        List of team/department names
    """
    departments = set()

    opps = frappe.get_all(
        "Opportunity",
        filters={"status": ["not in", ["Closed", "Lost", "Converted"]]},
        fields=["name", "owner"]
    )

    if not opps:
        return []

    opp_names = [o.name for o in opps]
    assignment_map = _get_assignment_map(opp_names)

    assigned_users_set = set()
    for opp in opps:
        assigned_users = assignment_map.get(opp.name) or set()
        if not assigned_users:
            continue
        assigned_users_set.update(assigned_users)

    if not assigned_users_set:
        return []

    employee_depts = frappe.get_all(
        "Employee",
        filters={"user_id": ["in", list(assigned_users_set)], "status": "Active"},
        fields=["department"]
    )

    for row in employee_depts:
        if row.department:
            departments.add(row.department)

    return sorted(departments)
