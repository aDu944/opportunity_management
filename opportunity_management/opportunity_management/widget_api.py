"""Counts for the "O&G open opportunities" desktop widget (Ahmed, 2026-12-17).

Read only. The widget runs on Ahmed's Mac and calls this over SSH with
`bench --site erp.local execute opportunity_management.opportunity_management.widget_api.team_counts`,
so it needs no API key. One call returns both rows of circles:

  opportunities - open Opportunities (status Open) per member of `department`, by Responsible Party
  shop          - open shop requests per person assigned, read live from shop-erp's feed
                  (shop_requests.team_rows), whatever their department

Each person: open, soon (closing today .. +7 days), overdue (closing date passed), and `items`, their
list (Tender Hub's dashboard opens it on a click). An item shared by two people is in both lists and
counts once for each; `total` counts each item once.
"""

import frappe
from frappe.utils import cint, getdate, nowdate

from opportunity_management.opportunity_management.closing import clock

# Also callable over the API (Tender Hub's dashboard, as tender-bot), by these roles only.
ALLOWED_ROLES = ("System Manager", "O&G Manager", "Management")

SOON_DAYS = 7


def _english_name(user, fallback):
    if user and "@" in user:
        name = frappe.db.get_value("User", user, "full_name")
        if name:
            return name
    return fallback or user or "?"


SHOP_HQ = "https://shop.alkhora.com/hq/requests/{}/"


def _days(closing, today):
    return (getdate(closing) - today).days if closing else None


def _opportunities(department):
    """Open Opportunities per member of `department` (by Responsible Party), each person
    with their list. A shared Opportunity is in every owner's list; `total` counts it once."""
    today = getdate(nowdate())
    frappe.db.sql("SET SESSION SQL_BIG_SELECTS=1")
    rows = frappe.db.sql(
        """
        SELECT e.name AS emp, COALESCE(NULLIF(u.full_name, ''), e.employee_name) AS person,
          e.user_id AS user, o.name AS opp, o.customer_name, o.party_name, o.title,
          o.custom_tender_no AS tender_no, o.custom_tender_title AS tender_title,
          o.expected_closing AS closing, o.custom_closing_time AS closing_time,
          o.opportunity_amount AS amount, o.currency,
          COALESCE(o.custom_rfq_folder_url, o.custom_import_folder_url) AS folder
        FROM `tabEmployee` e
        LEFT JOIN `tabUser` u ON u.name = e.user_id
        LEFT JOIN `tabResponsible Party` rp ON (rp.user_id = e.user_id OR rp.employee = e.name)
        LEFT JOIN `tabOpportunity Responsible Party` orp ON orp.responsible_party = rp.name
        LEFT JOIN `tabOpportunity` o ON o.name = orp.parent AND o.status = 'Open'
        WHERE e.status = 'Active' AND e.department = %(dept)s
        ORDER BY person, o.expected_closing
        """,
        {"dept": department},
        as_dict=True,
    )
    people, owners = {}, {}
    for r in rows:
        p = people.setdefault(r.emp, {"name": r.person, "user": r.user, "open": 0, "soon": 0,
                                      "overdue": 0, "items": []})
        if not r.opp or any(i["name"] == r.opp for i in p["items"]):
            continue
        days = _days(r.closing, today)
        p["open"] += 1
        if days is not None and days < 0:
            p["overdue"] += 1
        elif days is not None and days <= SOON_DAYS:
            p["soon"] += 1
        owners.setdefault(r.opp, []).append(r.person)
        p["items"].append({
            "name": r.opp,
            "customer": r.customer_name or r.party_name or "",
            "tender_no": r.tender_no or "",
            "title": r.tender_title or r.title or "",
            "closing": str(r.closing) if r.closing else None,
            "closing_time": clock(r.closing_time),
            "days": days,
            "amount": float(r.amount or 0),
            "currency": r.currency or "",
            "folder": r.folder or "",
        })
    for p in people.values():
        for i in p["items"]:
            i["with"] = [n for n in owners.get(i["name"], []) if n != p["name"]]
        # Overdue first (most overdue on top), then nearest closing, undated last.
        p["items"].sort(key=lambda i: (i["days"] is None, i["days"] if i["days"] is not None else 0))
    ordered = sorted(people.values(), key=lambda p: (-p["open"], p["name"]))
    return {"total": len(owners), "people": ordered}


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
        names = [_english_name(a.get("user"), a.get("employee")) for a in assignees]
        record = row.get("shop_record") or row.get("name")
        item = {
            "name": row.get("shop_rfq") or row.get("name"),
            "customer": row.get("customer") or "",
            "reference": row.get("customer_reference") or "",
            "closing": str(row.get("closing_date")) if row.get("closing_date") else None,
            "days": days,
            "stage": row.get("status") or "",
            "parts": [
                {"code": i.get("item_code") or "", "name": i.get("item_name") or "", "qty": i.get("qty")}
                for i in (row.get("items") or [])[:6]
            ],
            "parts_total": len(row.get("items") or []),
            "url": SHOP_HQ.format(record) if record else "",
        }
        for a, name in zip(assignees, names):
            key = (a.get("user") or a.get("employee")).lower()
            if key not in counts:
                counts[key] = {"name": name, "user": a.get("user") if "@" in (a.get("user") or "") else None,
                               "open": 0, "soon": 0, "overdue": 0, "items": []}
            c = counts[key]
            c["open"] += 1
            if days is not None and days < 0:
                c["overdue"] += 1
            elif days is not None and days <= SOON_DAYS:
                c["soon"] += 1
            c["items"].append({**item, "with": [n for n in names if n != name]})
    for c in counts.values():
        c["items"].sort(key=lambda i: (i["days"] is None, i["days"] if i["days"] is not None else 0))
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
