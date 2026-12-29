"""Leave decisions (app and email links), today's leave, deleting a request.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe import _
from frappe.utils import nowdate, getdate

from opportunity_management.opportunity_management import checkin_exempt
from opportunity_management.opportunity_management.time_off_pure import is_whole_day


def _decide_leave(name, new_status, actor):
    """Apply an approve / reject decision through the document lifecycle.

    Uses the ORM and a SINGLE submit() pass rather than frappe.db.set_value:
    set_value writes the column only, so validate / on_submit never run and the
    Leave Ledger Entry + Attendance update never happen - the document stays in
    Draft while reading "Approved". One pass, not save()+submit(), because
    Frappe runs on_update for BOTH and ess_hooks.on_leave_application_update
    has no has_value_changed guard, so two passes would double the employee's
    email and FCM push.

    Runs as `actor` so attribution and permission checks are correct. Raises on
    failure so the caller reports the truth instead of a success page.
    """
    # frappe.set_user() rewrites the session IN PLACE: sid becomes the user's email and
    # session.data (which holds the CSRF token) is emptied, and setting the user back
    # restores neither. The one-click email link then rendered its confirmation page with
    # no CSRF token, the page's own follow-up POST failed, and the approver saw
    # "Invalid Request" over a leave that had in fact been approved (Ahmed, 2026-12-17).
    # Keep both and put them back.
    original = frappe.session.user
    original_sid = frappe.local.session.sid
    original_data = frappe.local.session.data
    try:
        frappe.set_user(actor)
        doc = frappe.get_doc("Leave Application", name)
        if doc.docstatus == 2:
            frappe.throw("This leave was cancelled and cannot be modified.")
        if doc.docstatus == 1:
            # `status` is allow_on_submit=0: it cannot be changed after submit.
            frappe.throw("This leave is already submitted. Reversing the "
                         "decision requires cancel and amend.")
        doc.status = new_status
        doc.leave_approver = actor
        doc.submit()                 # validate -> on_update -> on_submit
        # `status` is permlevel 1. If `actor` lacked permlevel-1 write, Frappe
        # would DROP the change silently and on_submit would fail obscurely.
        if doc.status != new_status or doc.docstatus != 1:
            frappe.throw("The decision did not persist (status={0}, docstatus={1}). "
                         "Check permlevel-1 write access on Leave Application."
                         .format(doc.status, doc.docstatus))
        frappe.db.commit()
        return doc
    finally:
        frappe.set_user(original)
        frappe.local.session.sid = original_sid
        frappe.local.session.data = original_data


@frappe.whitelist(allow_guest=True)
def approve_leave_via_email(name=None, action=None, user=None, exp=None, token=None):
    """One-click leave approve / reject from a signed URL in the notification
    email. Validates: HMAC signature (site secret) + expiry (14 days) +
    recipient has an HR role. On success sets the status, sets
    leave_approver for attribution, and SUBMITS the document via
    `_decide_leave`, then shows a small confirmation page. Failures are
    reported on that page rather than shown as success.
    """
    from opportunity_management.opportunity_management.ess_hooks import (
        _sign_leave_action,
    )

    def _page(title, msg, ok):
        # ok: True = done (green), False = failed (red), None = nothing to do (amber)
        ink, mark, color = {True: ("#2E7D32", "✓", "green"),
                            False: ("#C62828", "✗", "red"),
                            None: ("#B26A00", "!", "orange")}[ok]
        html = (
            f"<div style='max-width:440px;margin:40px auto;text-align:center;"
            f"font-family:-apple-system,Segoe UI,sans-serif'>"
            f"<div style='width:72px;height:72px;margin:0 auto 16px;"
            f"background:{ink};color:white;"
            f"font-size:36px;border-radius:50%;display:flex;align-items:center;"
            f"justify-content:center'>{mark}</div>"
            f"<h2 style='color:{ink};margin:0 0 8px'>"
            f"{title}</h2><p style='color:#555;font-size:15px;line-height:1.5'>{msg}</p></div>"
        )
        frappe.respond_as_web_page(title, html, indicator_color=color)

    if not (name and action and user and exp and token):
        return _page("Invalid Link", "Missing required parameters.", ok=False)

    action = action.lower()
    if action not in ("approve", "reject"):
        return _page("Invalid Link", "Unknown action.", ok=False)

    if _sign_leave_action(name, action, user, exp) != token:
        return _page("Invalid Link", "This link has been tampered with or "
                     "is invalid.", ok=False)

    try:
        if int(exp) < int(frappe.utils.now_datetime().timestamp()):
            return _page("Link Expired",
                         "This action link has expired. Please open the leave "
                         "application in ERPNext to review it.", ok=False)
    except (TypeError, ValueError):
        return _page("Invalid Link", "Malformed expiry.", ok=False)

    roles = set(frappe.get_roles(user) or [])
    if not (roles & {"HR Manager", "HR User", "System Manager"}):
        return _page("Not Authorized",
                     f"{user} does not have permission to approve leave.",
                     ok=False)

    if not frappe.db.exists("Leave Application", name):
        return _page("Not Found", "This leave application no longer exists.",
                     ok=False)

    from frappe.utils import escape_html

    cur = frappe.db.get_value(
        "Leave Application", name,
        ["status", "docstatus", "leave_approver", "modified_by", "modified", "employee_name"],
        as_dict=True)
    new_status = "Approved" if action == "approve" else "Rejected"
    emp_name = escape_html(cur.employee_name or name)

    # Someone already decided - possibly another approver from their own copy of the
    # email. Say who and when instead of acting again (Ahmed, 2026-12-17).
    if cur.docstatus == 2:
        return _page("Leave Cancelled",
                     f"This leave request for <b>{emp_name}</b> was cancelled. "
                     "Nothing was changed.", ok=None)
    if cur.docstatus == 1 or cur.status in ("Approved", "Rejected"):
        # The email and mobile paths set leave_approver to whoever acted; a leave
        # submitted from the Desk keeps its assigned approver there, and the person who
        # submitted it is the last modifier. No Version history is kept for this doctype.
        decider = (cur.modified_by or cur.leave_approver) if cur.docstatus == 1 else cur.leave_approver
        who = escape_html(frappe.db.get_value("User", decider, "full_name") or decider or "someone")
        if decider and decider == user:
            who += " (you)"
        when = frappe.utils.format_datetime(cur.modified, "d MMM yyyy, h:mm a")
        state = (cur.status or "decided").lower()
        msg = (f"This leave request for <b>{emp_name}</b> was already <b>{state}</b> "
               f"by <b>{who}</b> on {escape_html(when)}. Nothing was changed.")
        if cur.status != new_status:
            msg += (f"<br><br>Your {action} was not applied. To reverse the decision, "
                    "cancel the leave in the ERP and amend it.")
        return _page(f"Already {cur.status}", msg, ok=True if cur.status == new_status else None)

    # Go through the document lifecycle so the leave is actually SUBMITTED and
    # the ledger entry / attendance update happen. The employee notification is
    # fired by the on_update doc event, so it is not called manually here.
    try:
        _decide_leave(name, new_status, user)
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "approve_leave_via_email")
        return _page("Could Not Save",
                     "ERPNext refused this change: "
                     + frappe.utils.strip_html(str(e)).strip()[:300], ok=False)

    return _page(
        f"Leave {new_status}",
        f"You have <b>{new_status.lower()}</b> the leave request for "
        f"<b>{emp_name}</b>. The employee has been notified.",
        ok=True,
    )


@frappe.whitelist()
def act_on_leave(name, action):
    """Mobile approvals — approve or reject a Leave Application.

    Sets the status and SUBMITS via `_decide_leave`, so the Leave Ledger
    Entry and the Attendance update actually happen. Do NOT go back to
    frappe.db.set_value here: it writes the column only, leaving the
    document in Draft while it reads "Approved" - no ledger entry, no
    attendance, no balance deducted. (A REST PUT carrying docstatus: 1
    fails because Frappe refuses docstatus changes through save(); the
    answer is submit(), not set_value.) The employee notification is
    fired by the on_update doc event, so never call it manually.

    Auth: caller must either be the leave_approver on the document, hold
    HR Manager / HR User / System Manager, OR be a direct manager (Sales
    Manager / Ops Manager / etc.) with 'Leave Approver' role. Keeps the
    mobile flow safe without exposing full leave-application write access.
    """
    action = (action or "").lower()
    if action not in ("approve", "reject"):
        frappe.throw("action must be 'approve' or 'reject'")
    if not frappe.db.exists("Leave Application", name):
        frappe.throw(f"Leave Application {name} does not exist")

    caller = frappe.session.user
    roles = set(frappe.get_roles(caller) or [])
    doc_approver = frappe.db.get_value("Leave Application", name, "leave_approver")
    is_privileged = bool(roles & {"HR Manager", "HR User", "System Manager"})
    if not is_privileged and doc_approver != caller and "Leave Approver" not in roles:
        frappe.throw("You are not authorized to act on this leave request.")

    current_status = frappe.db.get_value("Leave Application", name, "status")
    new_status = "Approved" if action == "approve" else "Rejected"
    if current_status == new_status:
        return {"ok": True, "already": True, "status": new_status}

    # Same lifecycle path as the email approval; the on_update doc event sends
    # the employee notification, so it is not fired manually here.
    doc = _decide_leave(name, new_status, caller)
    return {"ok": True, "status": doc.status, "docstatus": doc.docstatus}


@frappe.whitelist()
def get_todays_leave_status(user=None):
    """If the caller already has an approved leave covering today, return a
    short summary so the mobile home card can render an 'on leave today'
    chip instead of pushing them toward a check-in / late-check-in action.

    Returns {"on_leave": bool, "leave_type": str|None, "name": str|None,
             "from_date": ISO, "to_date": ISO, "checkin_exempt": bool}.
    """
    user = user or frappe.session.user
    emp_id = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if not emp_id:
        return {"on_leave": False, "checkin_exempt": False}
    exempt = checkin_exempt.is_exempt_employee(emp_id)

    today = getdate(nowdate())
    row = frappe.db.get_all(
        "Leave Application",
        filters={
            "employee": emp_id,
            "status": "Approved",
            "docstatus": 1,
            "from_date": ["<=", today],
            "to_date": [">=", today],
        },
        fields=["name", "leave_type", "from_date", "to_date", "half_day",
                "custom_from_time", "custom_to_time"],
        order_by="from_date desc",
    )
    # The app hides Check in and Check out for whoever is "on leave"; a few
    # hours off (a late check-in included) is still a working day.
    row = [r for r in row if is_whole_day(r)]
    if not row:
        return {"on_leave": False, "checkin_exempt": exempt}

    r = row[0]
    return {
        "on_leave": True,
        "name": r["name"],
        "leave_type": r["leave_type"],
        "from_date": str(r["from_date"]),
        "to_date": str(r["to_date"]),
        "checkin_exempt": exempt,
    }


@frappe.whitelist()
def delete_leave_application(name):
    """Delete a Leave Application from the mobile app.

    Two callers share this endpoint:

    * the Approvals list — an approver removing someone else's request;
    * the Leave page "الطلبات" tab, which lists the caller's OWN requests
      and offers the same swipe-to-delete.

    So authorization allows either an approver (doc leave_approver, the
    Leave Approver role, or HR Manager / HR User / System Manager) or the
    employee who raised the request. A plain employee may only withdraw a
    request that is still pending — once it is Approved the leave balance
    has been consumed, so removing it is an HR/approver action.

    Cancels first if the doc is submitted so the delete succeeds without
    hitting the "Cannot delete a submitted document" guard.
    """
    if not frappe.db.exists("Leave Application", name):
        frappe.throw(_("Leave Application {0} does not exist").format(name))

    caller = frappe.session.user
    roles = set(frappe.get_roles(caller) or [])
    doc_approver, doc_employee, doc_status, doc_docstatus = frappe.db.get_value(
        "Leave Application", name,
        ["leave_approver", "employee", "status", "docstatus"],
    )
    is_privileged = bool(roles & {"HR Manager", "HR User", "System Manager"})
    is_approver = (doc_approver == caller) or ("Leave Approver" in roles)

    caller_employee = frappe.db.get_value(
        "Employee", {"user_id": caller}, "name"
    )
    is_owner = bool(caller_employee) and caller_employee == doc_employee

    if not (is_privileged or is_approver or is_owner):
        frappe.throw(_("You are not authorized to delete this leave request."))

    # A plain employee may only withdraw their own DRAFT request.
    #
    # Draft is the right line rather than "not yet Approved": the late
    # check-in flow (submit_late_checkin_leave) auto-creates and SUBMITS a
    # half-day Time-Off leave with status "Open", so a "not Approved" test
    # would let an employee swipe away the very leave that records their
    # lateness. Anything already submitted is an approver/HR action.
    if is_owner and not (is_privileged or is_approver):
        if doc_docstatus == 1:
            if doc_status == "Approved":
                frappe.throw(
                    _("This leave request has already been approved. "
                      "Ask HR or your approver to remove it.")
                )
            frappe.throw(
                _("This leave request has already been submitted. "
                  "Ask HR or your approver to remove it.")
            )
        if doc_docstatus == 2:
            frappe.throw(
                _("This leave request has been cancelled. "
                  "Ask HR or your approver to remove it.")
            )

    docstatus = frappe.db.get_value("Leave Application", name, "docstatus")
    if docstatus == 1:
        # Cancel first — Frappe blocks delete on submitted docs.
        doc = frappe.get_doc("Leave Application", name)
        doc.flags.ignore_permissions = True
        doc.cancel()

    frappe.delete_doc("Leave Application", name, ignore_permissions=True,
                      force=True)
    frappe.db.commit()
    return {"ok": True, "name": name}
