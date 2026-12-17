"""Earlier Opportunities carrying the same items as a new tender (Ahmed, 2026-12-17).

PetroChina WQ1 published PC1808A (E3463) with exactly the three ladders of PC1808 (E3442),
already quoted as INQ-609; WQ2 re-issued 2100007593 as 2100007640. Tender Hub compares a
new tender with the tenders it holds, but the earlier one is often only here (Tender Hub
never stored E3442's items). Tender Hub asks here with the new tender's item texts.

Matched on Opportunity Item.description, which keeps the buyer's own words (item_name is
the parser's short rewrite and varies between two parses of the same list).
"""

import json
import re

import frappe
from frappe.utils import add_days, nowdate

ALLOWED_ROLES = ("System Manager", "O&G Manager", "Management")
MATCH_SHARE = 0.6


def _norm(text) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"[^A-Z0-9]+", " ", text.upper()).strip()


@frappe.whitelist()
def find_same_items(items, customer_codes=None, exclude=None, days=365):
    """Opportunities whose lines match `items` (a JSON list of item description strings).

    `customer_codes`: JSON list of Opportunity.custom_abr values to look among (the
    tender's customer); `exclude`: the tender's own Opportunity. Returns the matches,
    best first: [{name, tender_no, status, created, matched, total, responsible}]."""
    frappe.only_for(ALLOWED_ROLES)
    if isinstance(items, str):
        items = json.loads(items)
    if isinstance(customer_codes, str):
        customer_codes = json.loads(customer_codes) if customer_codes else []
    mine = {k for k in (_norm(t) for t in items or []) if k}
    if not mine:
        return []

    params = {"since": add_days(nowdate(), -int(days or 365)), "exclude": exclude or ""}
    where = ["o.creation >= %(since)s", "o.name != %(exclude)s", "IFNULL(i.custom_is_title_row, 0) = 0"]
    if customer_codes:
        where.append("o.custom_abr IN %(codes)s")
        params["codes"] = tuple(customer_codes)
    rows = frappe.db.sql(
        f"""
        SELECT o.name, o.custom_tender_no AS tender_no, o.status, DATE(o.creation) AS created,
               i.description, i.item_name
        FROM `tabOpportunity` o JOIN `tabOpportunity Item` i ON i.parent = o.name
        WHERE {' AND '.join(where)}
        """,
        params,
        as_dict=True,
    )
    by_opp = {}
    for r in rows:
        o = by_opp.setdefault(r.name, {"name": r.name, "tender_no": r.tender_no, "status": r.status,
                                       "created": str(r.created), "keys": set()})
        k = _norm(r.description) or _norm(r.item_name)
        if k:
            o["keys"].add(k)

    out = []
    for o in by_opp.values():
        shared = len(mine & o["keys"])
        total = max(len(mine), len(o["keys"]))
        ok = shared == 1 if total == 1 else (total and shared / total >= MATCH_SHARE)
        if shared and ok:
            out.append({k: v for k, v in o.items() if k != "keys"} | {"matched": shared, "total": total})
    for o in out:
        o["responsible"] = _responsible(o["name"])
    out.sort(key=lambda o: (-(o["matched"] / o["total"]), o["created"]), reverse=False)
    return out[:5]


def _responsible(opportunity):
    names = []
    for rp in frappe.get_all("Opportunity Responsible Party", filters={"parent": opportunity},
                             pluck="responsible_party"):
        user = frappe.db.get_value("Responsible Party", rp, "user_id")
        name = (frappe.db.get_value("User", user, "full_name") if user else None) \
            or frappe.db.get_value("Responsible Party", rp, "display_name") or rp
        if name not in names:
            names.append(name)
    return names
