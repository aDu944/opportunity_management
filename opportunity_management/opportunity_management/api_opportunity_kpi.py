"""Opportunity KPIs per user, employee and team.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe.utils import nowdate, getdate, date_diff

from opportunity_management.opportunity_management.api_opportunity_base import (
    _get_assigned_user_ids,
)


@frappe.whitelist()
def get_opportunity_kpi(user=None, date_range="all", from_date=None, to_date=None):
    """
    Get KPI metrics for opportunity completion.
    
    Args:
        user: Optional - filter by specific user, otherwise shows all
        date_range: 'all', 'month', 'quarter', 'year' (deprecated, use from_date/to_date)
        from_date: Optional - start date for filtering
        to_date: Optional - end date for filtering
    
    Returns:
        Dictionary with KPI metrics including on-time completion rate
    """
    filters = {
        "status": ["in", ["Converted", "Closed", "Lost"]]
    }
    
    # Apply date filter - prioritize from_date/to_date over date_range
    if from_date and to_date:
        filters["modified"] = ["between", [getdate(from_date), getdate(to_date)]]
    elif date_range and date_range != "all":
        today = getdate(nowdate())
        if date_range == "month":
            filters["modified"] = [">=", frappe.utils.add_months(today, -1)]
        elif date_range == "quarter":
            filters["modified"] = [">=", frappe.utils.add_months(today, -3)]
        elif date_range == "year":
            filters["modified"] = [">=", frappe.utils.add_months(today, -12)]
    
    # Get closed opportunities
    opportunities = frappe.get_all(
        "Opportunity",
        filters=filters,
        fields=["name", "expected_closing", "modified", "creation", "status", "party_name"]
    )
    
    # Get all open opportunities (for still_open count)
    open_filters = {
        "status": ["not in", ["Converted", "Closed", "Lost"]]
    }
    if from_date and to_date:
        # For open opportunities, check if they have expected_closing in range
        open_filters["expected_closing"] = ["between", [getdate(from_date), getdate(to_date)]]
    
    open_opportunities = frappe.get_all(
        "Opportunity",
        filters=open_filters,
        fields=["name", "expected_closing"]
    )
    
    # Calculate metrics
    total_closed = len(opportunities)
    completed_on_time = 0
    completed_late = 0
    
    completion_days = []
    for opp in opportunities:
        if opp.expected_closing and opp.modified:
            closing_date = getdate(opp.expected_closing)
            completed_date = getdate(opp.modified)
            
            if completed_date <= closing_date:
                completed_on_time += 1
            else:
                completed_late += 1

        if opp.creation and opp.modified:
            completion_days.append(date_diff(getdate(opp.modified), getdate(opp.creation)))
    
    # Calculate total assigned (closed + open)
    total_assigned = total_closed + len(open_opportunities)
    completed = total_closed
    still_open = len(open_opportunities)

    overdue_open = 0
    for opp in open_opportunities:
        if opp.expected_closing and getdate(opp.expected_closing) < getdate(nowdate()):
            overdue_open += 1

    overdue_rate = (overdue_open / still_open * 100) if still_open > 0 else 0

    median_close_days = 0
    if completion_days:
        completion_days.sort()
        mid = len(completion_days) // 2
        if len(completion_days) % 2 == 0:
            median_close_days = (completion_days[mid - 1] + completion_days[mid]) / 2
        else:
            median_close_days = completion_days[mid]
    
    # Calculate per-user metrics if needed
    user_metrics = {}
    if not user:
        user_metrics = calculate_user_metrics(date_range, from_date, to_date)
    
    on_time_rate = (completed_on_time / total_closed * 100) if total_closed > 0 else 0
    
    return {
        "total": total_assigned,  # Frontend expects 'total'
        "completed": completed,  # Frontend expects 'completed'
        "still_open": still_open,  # Frontend expects 'still_open'
        "total_closed": total_closed,  # Keep for backward compatibility
        "completed_on_time": completed_on_time,
        "completed_late": completed_late,
        "on_time_rate": round(on_time_rate, 1),
        "overdue_open": overdue_open,
        "overdue_rate": round(overdue_rate, 1),
        "median_close_days": round(median_close_days, 1),
        "user_metrics": user_metrics,
        "date_range": date_range,
    }


@frappe.whitelist()
def get_kpi_by_employee(from_date=None, to_date=None):
    """
    Get KPI metrics broken down by employee.
    
    Args:
        from_date: Optional - start date for filtering
        to_date: Optional - end date for filtering
    
    Returns:
        List of employee metrics
    """
    return get_kpi_breakdown("employee", from_date, to_date)


@frappe.whitelist()
def get_kpi_by_team(from_date=None, to_date=None):
    """
    Get KPI metrics broken down by team.
    
    Args:
        from_date: Optional - start date for filtering
        to_date: Optional - end date for filtering
    
    Returns:
        List of team metrics
    """
    return get_kpi_breakdown("team", from_date, to_date)


def get_kpi_breakdown(breakdown_type="employee", from_date=None, to_date=None):
    """
    Calculate KPI breakdown by employee or team.
    
    Args:
        breakdown_type: 'employee' or 'team'
        from_date: Optional - start date for filtering
        to_date: Optional - end date for filtering
    """
    breakdown_data = {}

    def _get_key_and_name(user_id):
        user_doc = frappe.get_doc("User", user_id)
        employee_name = user_doc.full_name or user_id

        if breakdown_type == "team":
            employee = frappe.db.get_value("Employee", {"user_id": user_id}, "name")
            if employee:
                emp_doc = frappe.get_doc("Employee", employee)
                team = getattr(emp_doc, "department", None) or getattr(emp_doc, "designation", None) or "Unassigned"
            else:
                team = "Unassigned"
            return team, "team", team

        return user_id, "employee_name", employee_name

    closed_filters = {"status": ["in", ["Converted", "Closed", "Lost"]]}
    if from_date and to_date:
        closed_filters["modified"] = ["between", [getdate(from_date), getdate(to_date)]]

    closed_opps = frappe.get_all(
        "Opportunity",
        filters=closed_filters,
        fields=["name", "expected_closing", "modified"]
    )

    for opp_row in closed_opps:
        opp = frappe.get_doc("Opportunity", opp_row.name)
        assigned_users = _get_assigned_user_ids(opp)
        if not assigned_users:
            continue

        for user_id in assigned_users:
            key, name_field, name_value = _get_key_and_name(user_id)
            if key not in breakdown_data:
                breakdown_data[key] = {
                    name_field: name_value,
                    "total": 0,
                    "completed": 0,
                    "completed_on_time": 0,
                    "completed_late": 0,
                    "still_open": 0,
                    "on_time_rate": 0
                }

            breakdown_data[key]["total"] += 1
            breakdown_data[key]["completed"] += 1

            if opp_row.expected_closing and opp_row.modified:
                closing_date = getdate(opp_row.expected_closing)
                completed_date = getdate(opp_row.modified)
                if completed_date <= closing_date:
                    breakdown_data[key]["completed_on_time"] += 1
                else:
                    breakdown_data[key]["completed_late"] += 1

    open_opps = frappe.get_all(
        "Opportunity",
        filters={"status": ["not in", ["Converted", "Closed", "Lost"]]},
        fields=["name"]
    )

    for opp_row in open_opps:
        opp = frappe.get_doc("Opportunity", opp_row.name)
        assigned_users = _get_assigned_user_ids(opp)
        if not assigned_users:
            continue

        for user_id in assigned_users:
            key, name_field, name_value = _get_key_and_name(user_id)
            if key not in breakdown_data:
                breakdown_data[key] = {
                    name_field: name_value,
                    "total": 0,
                    "completed": 0,
                    "completed_on_time": 0,
                    "completed_late": 0,
                    "still_open": 0,
                    "on_time_rate": 0
                }
            breakdown_data[key]["total"] += 1
            breakdown_data[key]["still_open"] += 1
    
    # Calculate percentages and prepare result
    result = []
    for key, data in breakdown_data.items():
        if data["completed"] > 0:
            data["on_time_rate"] = round(data["completed_on_time"] / data["completed"] * 100, 1)
        else:
            data["on_time_rate"] = 0
        
        result.append(data)
    
    # Sort by on-time rate descending
    result.sort(key=lambda x: x["on_time_rate"], reverse=True)
    
    return result


def calculate_user_metrics(date_range="all", from_date=None, to_date=None):
    """Calculate KPI metrics per user."""
    closed_filters = {"status": ["in", ["Converted", "Closed", "Lost"]]}
    if from_date and to_date:
        closed_filters["modified"] = ["between", [getdate(from_date), getdate(to_date)]]

    closed_opps = frappe.get_all(
        "Opportunity",
        filters=closed_filters,
        fields=["name", "expected_closing", "modified"]
    )

    user_data = {}

    for opp_row in closed_opps:
        opp = frappe.get_doc("Opportunity", opp_row.name)
        assigned_users = _get_assigned_user_ids(opp)
        if not assigned_users:
            continue

        for user in assigned_users:
            if user not in user_data:
                user_data[user] = {
                    "user": user,
                    "user_name": frappe.db.get_value("User", user, "full_name") or user,
                    "total": 0,
                    "on_time": 0,
                    "late": 0
                }

            user_data[user]["total"] += 1
            if opp_row.expected_closing and opp_row.modified:
                closing_date = getdate(opp_row.expected_closing)
                completed_date = getdate(opp_row.modified)
                if completed_date <= closing_date:
                    user_data[user]["on_time"] += 1
                else:
                    user_data[user]["late"] += 1
    
    # Calculate percentages
    for user, data in user_data.items():
        if data["total"] > 0:
            data["on_time_rate"] = round(data["on_time"] / data["total"] * 100, 1)
        else:
            data["on_time_rate"] = 0
    
    # Sort by on-time rate descending
    sorted_users = sorted(user_data.values(), key=lambda x: x["on_time_rate"], reverse=True)
    
    return sorted_users
