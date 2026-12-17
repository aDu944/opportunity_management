"""Counts for the "O&G open opportunities" desktop widget (Ahmed, 2026-12-17).

Read only. The widget runs on Ahmed's Mac and calls this over SSH with
`bench --site erp.local execute opportunity_management.opportunity_management.widget_api.team_counts`,
so it needs no API key. One call returns both rows of circles:

  opportunities - open Opportunities (status Open) per member of `department`, by Responsible Party
  shop          - open shop requests per person assigned, read live from shop-erp's feed
                  (shop_requests.team_rows), whatever their department

Each person: open, soon (closing today .. +7 days), overdue (closing date passed). An item shared by
two people counts once for each; `total` counts each item once.
"""

import frappe
from frappe.utils import cint, getdate, nowdate

# Also callable over the API (Tender Hub's dashboard, as tender-bot), by these roles only.
ALLOWED_ROLES = ("System Manager", "O&G Manager", "Management")

SOON_DAYS = 7


def _english_name(user, fallback):
    if user and "@" in user:
        name = frappe.db.get_value("User", user, "full_name")
        if name:
            return name
    return fallback or user or "?"


def _opportunities(department):
    frappe.db.sql("SET SESSION SQL_BIG_SELECTS=1")
    people = frappe.db.sql(
        """
        SELECT COALESCE(NULLIF(u.full_name, ''), e.employee_name) AS name,
          COUNT(DISTINCT o.name) AS open,
          COUNT(DISTINCT CASE WHEN o.expected_closing BETWEEN CURDATE()
                AND CURDATE() + INTERVAL %(soon)s DAY THEN o.name END) AS soon,
          COUNT(DISTINCT CASE WHEN o.expected_closing < CURDATE() THEN o.name END) AS overdue
        FROM `tabEmployee` e
        LEFT JOIN `tabUser` u ON u.name = e.user_id
        LEFT JOIN `tabResponsible Party` rp ON (rp.user_id = e.user_id OR rp.employee = e.name)
        LEFT JOIN `tabOpportunity Responsible Party` orp ON orp.responsible_party = rp.name
        LEFT JOIN `tabOpportunity` o ON o.name = orp.parent AND o.status = 'Open'
        WHERE e.status = 'Active' AND e.department = %(dept)s
        GROUP BY e.name
        ORDER BY open DESC, name
        """,
        {"dept": department, "soon": SOON_DAYS},
        as_dict=True,
    )
    total = frappe.db.sql(
        """
        SELECT COUNT(DISTINCT o.name)
        FROM `tabOpportunity` o
        JOIN `tabOpportunity Responsible Party` orp ON orp.parent = o.name
        JOIN `tabResponsible Party` rp ON rp.name = orp.responsible_party
        JOIN `tabEmployee` e ON (e.user_id = rp.user_id OR e.name = rp.employee)
        WHERE o.status = 'Open' AND e.status = 'Active' AND e.department = %(dept)s
        """,
        {"dept": department},
    )[0][0]
    return {
        "total": int(total or 0),
        "people": [{k: (int(v) if k != "name" else v) for k, v in p.items()} for p in people],
    }


def _shop(department=None):
    """Open shop requests per person assigned. With `department`, only that department's
    people count, and `total` is the requests assigned to at least one of them."""
    from opportunity_management.opportunity_management import shop_requests as S

    out = {"enabled": S.enabled(), "total": 0, "unassigned": 0, "people": []}
    if not out["enabled"]:
        return out
    rows = S.team_rows(department, False) if department else S.team_rows(None, False)
    out["total"] = len(rows)
    counts = {}
    for row in rows:
        days = row.get("days_remaining")
        assignees = [a for a in row.get("assignees") or [] if a.get("user") or a.get("employee")]
        if department:
            assignees = [a for a in assignees if a.get("department") == department]
        if not assignees:
            out["unassigned"] += 1
            continue
        for a in assignees:
            key = (a.get("user") or a.get("employee")).lower()
            if key not in counts:
                counts[key] = {"name": _english_name(a.get("user"), a.get("employee")),
                               "open": 0, "soon": 0, "overdue": 0}
            c = counts[key]
            c["open"] += 1
            if days is not None and days < 0:
                c["overdue"] += 1
            elif days is not None and days <= SOON_DAYS:
                c["soon"] += 1
    out["people"] = sorted(counts.values(), key=lambda p: (-p["open"], p["name"]))
    return out


@frappe.whitelist()
def team_counts(department="Oil & Gas - AK", shop_department_only=0):
    """shop_department_only=1: the shop row counts only `department`'s people (Tender Hub,
    O&G only - Ahmed, 2026-12-17). Default 0 keeps every assignee (the desktop widget)."""
    frappe.only_for(ALLOWED_ROLES)
    return {
        "department": department,
        "date": str(getdate(nowdate())),
        "opportunities": _opportunities(department),
        "shop": _shop(department if cint(shop_department_only) else None),
    }
