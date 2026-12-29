"""Bank balances, account ledger, expense categories.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe.utils import flt


@frappe.whitelist()
def get_account_ledger(account, limit=100):
    """
    Return the last [limit] posted GL Entry rows for the given account, with
    a running balance.

    Restricted to System Manager / Accounts Manager — same gate as the
    Bank Balances tile.
    """
    try:
        limit = int(limit or 100)
    except (TypeError, ValueError):
        limit = 100

    roles = set(frappe.get_roles(frappe.session.user))
    if not ({"System Manager", "Accounts Manager"} & roles):
        return {"error": "permission_denied",
                "message": "Not permitted.",
                "entries": []}

    rows = frappe.db.sql(
        """
        SELECT
            name, posting_date, voucher_type, voucher_no,
            against, debit, credit, against_voucher_type,
            against_voucher, account_currency
        FROM `tabGL Entry`
        WHERE account = %(account)s AND is_cancelled = 0
        ORDER BY posting_date DESC, creation DESC
        LIMIT %(limit)s
        """,
        {"account": account, "limit": limit},
        as_dict=True,
    )

    # Compute the running balance *forward* (oldest → newest) then reverse.
    rows.reverse()
    running = 0.0
    for r in rows:
        debit = float(r.get("debit") or 0)
        credit = float(r.get("credit") or 0)
        running += debit - credit
        r["balance"] = running
        # Frappe Date / Datetime → ISO string for JSON
        pd = r.get("posting_date")
        r["posting_date"] = pd.isoformat() if hasattr(pd, "isoformat") else (pd or "")
    rows.reverse()

    return {
        "account": account,
        "account_currency": frappe.db.get_value(
            "Account", account, "account_currency") or "IQD",
        "entries": rows,
        "count": len(rows),
    }


@frappe.whitelist()
def get_bank_balances(company=None):
    """
    Return all GL accounts of type 'Bank' for the given company along with
    their current balance. Restricted to System Manager or Accounts Manager.
    """
    try:
        roles = set(frappe.get_roles(frappe.session.user))
        if not ({"System Manager", "Accounts Manager"} & roles):
            return {
                "error": "permission_denied",
                "message": "You need the System Manager or Accounts Manager role to view bank balances.",
                "company": None,
                "accounts": [],
            }

        if not company:
            company = frappe.defaults.get_user_default("Company") or frappe.db.get_value(
                "Company", {}, "name"
            )

        accounts = frappe.db.get_all(
            "Account",
            filters={
                "company": company,
                "account_type": "Bank",
                "is_group": 0,
                "disabled": 0,
            },
            fields=["name", "account_name", "account_currency"],
            order_by="account_name asc",
        )

        from erpnext.accounts.utils import get_balance_on
        today = frappe.utils.nowdate()
        results = []
        for acc in accounts:
            try:
                balance = get_balance_on(account=acc["name"], date=today)
            except Exception:
                balance = 0
            results.append({
                "name": acc["name"],
                "account_name": acc["account_name"],
                "account_currency": acc.get("account_currency") or "IQD",
                "balance": flt(balance),
            })
        return {"company": company, "accounts": results}
    except Exception:
        frappe.log_error(frappe.get_traceback(), "get_bank_balances error")
        return {
            "error": "server_error",
            "message": "Failed to load bank balances.",
            "company": None,
            "accounts": [],
        }


@frappe.whitelist()
def get_expense_categories():
    """Return active expense categories from ESS Mobile Settings.

    Categories now live as child rows on the ESS Mobile Settings single
    (child DocType: ESS Expense Category). Admins manage them inside the
    settings form rather than a separate list view.
    """
    try:
        s = frappe.get_single("ESS Mobile Settings")
    except Exception:
        return []

    rows = s.get("expense_categories") or []
    categories = []
    for r in rows:
        if not r.get("is_active"):
            continue
        cat = {
            "name": r.get("category_name") or "",
            "category_name": r.get("category_name") or "",
            "category_name_ar": r.get("category_name_ar") or "",
            "account": r.get("account") or "",
        }
        if cat["account"]:
            cat["account_currency"] = frappe.db.get_value(
                "Account", cat["account"], "account_currency"
            ) or "IQD"
        categories.append(cat)

    categories.sort(key=lambda c: c["category_name"].lower())
    return categories
