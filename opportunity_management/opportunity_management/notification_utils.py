"""
Utility functions for notifications
Helps determine who should receive opportunity notifications
"""

import frappe

# From-address for Tender Hub notifications. Frappe picks the Email Account
# whose email_id matches; if none exists it falls back to the default.
TENDER_HUB_SENDER = "Tender Hub <tender-bot@alkhora.com>"
from frappe import _


def get_department_managers(user_email):
    """
    Get all managers/system managers from the department of the given user.

    Args:
        user_email: Email of the user whose department we want to check

    Returns:
        List of user emails of managers/system managers in that department
    """
    if not user_email:
        return []

    try:
        # Get the employee record for this user
        employee = frappe.db.get_value(
            "Employee",
            {"user_id": user_email, "status": "Active"},
            ["name", "department"],
            as_dict=True
        )

        if not employee or not employee.department:
            frappe.log_error(
                f"No active employee or department found for user: {user_email}",
                "Get Department Managers"
            )
            return []

        department = employee.department

        # Get users with Management role in the same department
        managers = []
        management_role = frappe.db.sql("""
            SELECT DISTINCT e.user_id
            FROM `tabEmployee` e
            INNER JOIN `tabHas Role` hr ON hr.parent = e.user_id
            WHERE e.department = %(department)s
                AND e.status = 'Active'
                AND e.user_id IS NOT NULL
                AND e.user_id != ''
                AND hr.role = 'Management'
                AND hr.parenttype = 'User'
        """, {"department": department}, as_dict=True)

        for mgr in management_role:
            if mgr.user_id and mgr.user_id not in managers:
                managers.append(mgr.user_id)

        frappe.logger().info(
            f"Found {len(managers)} managers for department '{department}': {managers}"
        )

        return managers

    except Exception as e:
        frappe.log_error(
            f"Error getting department managers for {user_email}: {str(e)}",
            "Get Department Managers Error"
        )
        return []


# The unattended notification mailbox. It belongs in From and nowhere else: if it
# reaches To or Cc, every Reply-All in the thread mails a box nobody reads.
NOTIFICATION_MAILBOX = "erp@alkhora.com"


def split_opportunity_recipients(doc):
    """(to, cc) for an opportunity email: parties in To, their managers in Cc.

    Everything used to go into one set and the caller then sent ONE EMAIL PER ADDRESS,
    so an opportunity with two interested people produced two separate messages and
    neither reader could see who else had been told (Ahmed, 2026-10-25).

    To is whoever has to act - the responsible parties on the opportunity. Cc is
    whoever is watching - the department managers of those parties and of the person
    who created it. Nobody is listed twice, and the notification mailbox is in neither.
    """
    to, cc = [], []
    seen = set()

    def _add(bucket, email):
        email = (email or "").strip()
        if not email or "@" not in email:
            return
        low = email.lower()
        if low == NOTIFICATION_MAILBOX.lower() or low in seen:
            return
        seen.add(low)
        bucket.append(email)

    party_users = []
    for party in _get_opportunity_party_rows(doc):
        info = _get_responsible_party_info(party) or {}
        user_id = info.get("user_id")
        if user_id:
            party_users.append(user_id)
            _add(to, user_id)

    if not to:
        # No responsible party named yet. Fall back to whoever is assigned so the mail
        # still reaches a person instead of nobody.
        for email in get_opportunity_assignee_recipients_for_notification(doc) or []:
            _add(to, email)

    for user_id in party_users + [getattr(doc, "owner", None)]:
        if not user_id:
            continue
        for mgr in get_department_managers(user_id) or []:
            _add(cc, mgr)

    return to, cc


def notification_reply_to(to):
    """What Reply and Reply-All should target, or None.

    These are sent From the unattended notification mailbox, so without a Reply-To a
    reply goes nowhere anyone reads. Pointing it at the To list keeps the conversation
    among the responsible parties and their managers (Ahmed, 2026-10-25).
    """
    return ", ".join(to) if to else None


def tender_hub_to_cc(opportunity_name=None, watchers=None):
    """(to, cc) for a Tender Hub alert: ONE email that every reader sees addressed.

    On a linked Opportunity: its responsible parties in To; their department managers
    and the `watchers` (e.g. every O&G Manager) in Cc. With no Opportunity, or no
    responsible party on it, everyone goes in To. Send with expose_recipients="header",
    or Frappe rewrites To to just the reader and each person gets what looks like a
    private copy (Ahmed, 2026-12-17: "1 email with To and Cc").
    """
    to, cc = [], []
    if opportunity_name and frappe.db.exists("Opportunity", opportunity_name):
        to, cc = split_opportunity_recipients(frappe.get_doc("Opportunity", opportunity_name))
    seen = {e.lower() for e in to + cc}
    for e in watchers or []:
        e = (e or "").strip()
        if e and "@" in e and e.lower() not in seen and e.lower() != NOTIFICATION_MAILBOX.lower():
            seen.add(e.lower())
            cc.append(e)
    if not to:
        to, cc = cc, []
    return to, cc


def _attached_file_name(opportunity_name, a):
    """file_name of the Tender Hub file attached to the Opportunity, or None."""
    if not opportunity_name:
        return None
    try:
        from opportunity_management.opportunity_management.tender_files import clean_filename

        for n in [n for n in (a.get("nextcloud_name"), a.get("filename")) if n]:
            name = frappe.db.get_value(
                "File",
                {"attached_to_doctype": "Opportunity", "attached_to_name": opportunity_name,
                 "file_name": clean_filename(n)},
                "file_name", order_by="creation desc",
            )
            if name:
                return name
    except Exception:
        pass
    return None


def _public_file_link(opportunity_name, a):
    """A public, read-only Nextcloud link to the file, expiring 30 days after the tender closes, or None.

    Opens for anyone holding it, no account needed - the folder link fails for responsible parties outside
    the Nextcloud "Oil & Gas" group (Ahmed, 2026-12-17). Returns {"url", "download_url", "expires"}.
    """
    file_name = _attached_file_name(opportunity_name, a)
    if not file_name:
        return None
    try:
        from frappe.utils import add_days, getdate, today

        from alkhora_erp.nextcloud_mirror import public_link

        closing = frappe.db.get_value("Opportunity", opportunity_name, "expected_closing")
        start = max(getdate(closing), getdate(today())) if closing else getdate(today())
        return public_link(opportunity_name, file_name, add_days(start, 30))
    except Exception:
        frappe.log_error(title="Tender alert: public link failed",
                         message=f"{opportunity_name} / {file_name}\n\n" + frappe.get_traceback())
        return None


def _erp_file_link(opportunity_name, a):
    """Absolute ERPNext URL of a Tender Hub file attached to the Opportunity, or None.

    Private files are served behind the reader's ERPNext login and their read permission on the
    Opportunity, so this is the link every alert recipient can open.
    """
    if not opportunity_name:
        return None
    try:
        from opportunity_management.opportunity_management.tender_files import clean_filename

        names = [n for n in (a.get("nextcloud_name"), a.get("filename")) if n]
        for n in names:
            url = frappe.db.get_value(
                "File",
                {"attached_to_doctype": "Opportunity", "attached_to_name": opportunity_name,
                 "file_name": clean_filename(n)},
                "file_url", order_by="creation desc",
            )
            if url:
                # "Q&A 14.12.2026 - RFx ….rar": a raw space or & breaks the link in most mail clients.
                from urllib.parse import quote

                return frappe.utils.get_url(quote(url, safe="/"))
    except Exception:
        pass
    return None


def _nextcloud_docs_link(opportunity_name):
    """Nextcloud link to where an Opportunity's attachments are mirrored, or None.

    alkhora_erp.nextcloud_mirror puts them in the "RFQ Docs" subfolder of an RFQ-tree folder, and at the
    top of an import-tree folder. A file attached to the Opportunity is queued for the mirror at once.
    """
    if not opportunity_name:
        return None
    try:
        from urllib.parse import parse_qs, quote, urlsplit

        from alkhora_erp import nextcloud_mirror as nm

        row = frappe.db.get_value("Opportunity", opportunity_name, [nm.RFQ_FIELD, nm.IMPORT_FIELD], as_dict=True) or {}
        url = (row.get(nm.RFQ_FIELD) or "").strip()
        sub = nm.SOURCE_SUBFOLDER if url else ""
        url = url or (row.get(nm.IMPORT_FIELD) or "").strip()
        if not url:
            return None
        parts = urlsplit(url)
        folder = (parse_qs(parts.query).get("dir") or [""])[0].rstrip("/")
        if not folder:
            return url
        path = folder + ("/" + sub if sub else "")
        return f"{parts.scheme}://{parts.netloc}{parts.path}?dir={quote(path)}"
    except Exception:
        return None


def _role_users(role_name):
    if not role_name:
        return []
    return frappe.db.sql_list("""
        SELECT DISTINCT u.name FROM `tabUser` u
        INNER JOIN `tabHas Role` hr ON hr.parent = u.name AND hr.parenttype = 'User'
        WHERE u.enabled = 1 AND hr.role = %(role)s
          AND u.name NOT IN ('Guest', 'Administrator')
    """, {"role": role_name}) or []


def get_opportunity_notification_recipients(opportunity_name):
    """
    Get all recipients for opportunity notifications:
    1. Responsible engineers assigned to the opportunity
    2. Managers/System Managers from the department of the user who created/assigned

    Args:
        opportunity_name: Name of the Opportunity document

    Returns:
        List of unique user emails who should receive notifications
    """
    recipients = set()

    try:
        # Get the opportunity document
        opportunity = frappe.get_doc("Opportunity", opportunity_name)

        # 1. Get responsible parties/users
        for party in _get_opportunity_party_rows(opportunity):
            info = _get_responsible_party_info(party)
            if info.get("user_id"):
                recipients.add(info.get("user_id"))
            elif info.get("email"):
                recipients.add(info.get("email"))

        # 2. Get managers from the department of the user who owns/modified the opportunity
        # Try owner first (creator), then modified_by (last person who edited)
        assigner_email = opportunity.owner or opportunity.modified_by

        if assigner_email:
            dept_managers = get_department_managers(assigner_email)
            for mgr in dept_managers:
                recipients.add(mgr)

        frappe.logger().info(
            f"Opportunity {opportunity_name} recipients: {list(recipients)}"
        )

        return list(recipients)

    except Exception as e:
        frappe.log_error(
            f"Error getting notification recipients for {opportunity_name}: {str(e)}",
            "Get Notification Recipients Error"
        )
        return []


def get_opportunity_recipients_for_notification(doc, method=None):
    """
    Hook function to be called by notifications to get custom recipients.

    This can be used as a Server Script or in notification conditions.

    Args:
        doc: The document (Opportunity)
        method: The method name (optional)

    Returns:
        List of user emails
    """
    return get_opportunity_notification_recipients(doc.name)


def _get_responsible_party_info(party_name):
    """Resolve a Responsible Party/Employee/Shareholder to user_id/email."""
    info = {"user_id": None, "email": None}

    if not party_name:
        return info

    # Preferred: Responsible Party doctype (standalone)
    if frappe.db.exists("DocType", "Responsible Party") and frappe.db.exists("Responsible Party", party_name):
        party = frappe.get_doc("Responsible Party", party_name)

        user_id = getattr(party, "user_id", None)
        employee = getattr(party, "employee", None)
        shareholder = getattr(party, "shareholder", None)
        email = getattr(party, "email", None)

        if user_id:
            info["user_id"] = user_id
        if email:
            info["email"] = email

        if not info["user_id"] and employee:
            emp = frappe.db.get_value("Employee", employee, ["user_id", "prefered_email", "company_email", "personal_email"], as_dict=True)
            if emp:
                info["user_id"] = emp.user_id
                info["email"] = info["email"] or emp.prefered_email or emp.company_email or emp.personal_email

        if shareholder and not info["email"]:
            contact = frappe.db.get_value(
                "Dynamic Link",
                {"link_doctype": "Shareholder", "link_name": shareholder, "parenttype": "Contact"},
                "parent"
            )
            if contact:
                info["email"] = frappe.db.get_value("Contact", contact, "email_id")

        if info["user_id"] and not info["email"]:
            info["email"] = frappe.db.get_value("User", info["user_id"], "email")

        if not info["user_id"] and info["email"]:
            user_from_email = frappe.db.get_value("User", {"email": info["email"]}, "name")
            if user_from_email:
                info["user_id"] = user_from_email

        return info

    # Fallback: Employee ID directly
    if frappe.db.exists("Employee", party_name):
        emp = frappe.db.get_value("Employee", party_name, ["user_id", "prefered_email", "company_email", "personal_email"], as_dict=True)
        if emp:
            info["user_id"] = emp.user_id
            info["email"] = emp.prefered_email or emp.company_email or emp.personal_email
        return info

    # Fallback: Shareholder ID directly
    if frappe.db.exists("Shareholder", party_name):
        contact = frappe.db.get_value(
            "Dynamic Link",
            {"link_doctype": "Shareholder", "link_name": party_name, "parenttype": "Contact"},
            "parent"
        )
        if contact:
            info["email"] = frappe.db.get_value("Contact", contact, "email_id")
        return info

    # Legacy: Responsible Engineer as child table entry
    if frappe.db.exists("Responsible Engineer", party_name):
        engineer = frappe.get_doc("Responsible Engineer", party_name)
        employee = getattr(engineer, "employee", None)
        if employee:
            emp = frappe.db.get_value("Employee", employee, ["user_id", "prefered_email", "company_email", "personal_email"], as_dict=True)
            if emp:
                info["user_id"] = emp.user_id
                info["email"] = emp.prefered_email or emp.company_email or emp.personal_email
        return info

    return info


def _get_user_from_responsible_engineer(engineer_name):
    """Resolve to user_id for assignment logic."""
    return _get_responsible_party_info(engineer_name).get("user_id")


def _get_opportunity_party_rows(doc):
    """Return list of party identifiers from Responsible Party only."""
    parties = []
    if not doc:
        return parties

    if doc.get("custom_responsible_party"):
        for row in doc.custom_responsible_party:
            party = getattr(row, "responsible_party", None) or row.get("responsible_party")
            if party:
                parties.append(party)

    return parties


def get_opportunity_assigned_users(doc):
    """Return all assigned users for an Opportunity."""
    assigned_users = set()

    if not doc:
        return assigned_users

    for party in _get_opportunity_party_rows(doc):
        user_id = _get_user_from_responsible_engineer(party)
        if user_id:
            assigned_users.add(user_id)

    return assigned_users


def get_opportunity_assignee_recipients_for_notification(doc, method=None):
    """
    Hook function for Opportunity notifications (assignees + their managers).

    Recipients:
    1. All assigned users (custom_responsible_party or custom_resp_eng)
    2. Department managers/system managers of each assigned user
    3. Opportunity creator (owner)

    Args:
        doc: The Opportunity document
        method: The method name (optional)

    Returns:
        List of user emails
    """
    recipients = set()
    assigned_users = get_opportunity_assigned_users(doc)
    assigned_emails = set()

    if not doc:
        return []

    # Add assigned users and their department managers
    for user_id in assigned_users:
        recipients.add(user_id)
        dept_managers = get_department_managers(user_id)
        for mgr in dept_managers:
            recipients.add(mgr)

    # Add assignees with no user_id (e.g., shareholders)
    for party in _get_opportunity_party_rows(doc):
        info = _get_responsible_party_info(party)
        if info.get("email") and not info.get("user_id"):
            assigned_emails.add(info.get("email"))

    # Include the creator (assigner) explicitly
    if doc.owner:
        recipients.add(doc.owner)
        # Include owner's department managers as well
        owner_managers = get_department_managers(doc.owner)
        for mgr in owner_managers:
            recipients.add(mgr)

    for email in assigned_emails:
        recipients.add(email)

    recipients_list = list(recipients)
    frappe.logger().info(
        f"Opportunity {doc.name} notification recipients (assignees+managers): {recipients_list}"
    )
    return recipients_list


def set_opportunity_notification_recipients(doc, method=None):
    """
    Populate a custom field with notification recipients for ERPNext v15.

    Requires a custom field on Opportunity, e.g.:
    - fieldname: custom_notification_recipients
    - fieldtype: Small Text

    Stores a comma-separated list of emails for Notification "Receiver By Document Field".
    """
    if not doc:
        return

    fieldname = "custom_notification_recipients"

    # Only attempt if the field exists on the doc
    if not hasattr(doc, fieldname):
        return

    recipients = get_opportunity_assignee_recipients_for_notification(doc, method)
    doc.set(fieldname, ", ".join(recipients))


def send_closing_date_extended_notification(doc, method=None):
    """
    Send a dedicated notification when the Opportunity closing date is extended.

    Sends only when expected_closing increases compared to the previous value.
    """
    if not doc or not getattr(doc, "expected_closing", None):
        return

    try:
        # If user has set up a Notification, avoid sending duplicate emails
        if frappe.db.exists("Notification", {"document_type": "Opportunity", "enabled": 1, "name": "Opportunity Closing Date Extended"}):
            return

        if frappe.db.exists("Notification", {"document_type": "Opportunity", "enabled": 1, "email_template": "Opportunity Closing Date Extended"}):
            return

        previous = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
        if not previous or not getattr(previous, "expected_closing", None):
            return

        old_date = frappe.utils.getdate(previous.expected_closing)
        new_date = frappe.utils.getdate(doc.expected_closing)

        if not old_date or not new_date or new_date <= old_date:
            return

        # To = who must act, Cc = who is watching. One addressed email, not one per
        # person: see split_opportunity_recipients.
        to, cc = split_opportunity_recipients(doc)
        if not to and not cc:
            return

        template_name = "Opportunity Closing Date Extended"
        if not frappe.db.exists("Email Template", template_name):
            frappe.log_error(
                title="Closing Date Extended Notification Error",
                message=f"Email Template '{template_name}' not found. Skipping plain email.",
            )
            return

        template = frappe.get_doc("Email Template", template_name)
        message_html = template.response_html or template.response or ""
        subject = frappe.render_template(template.subject or "", {"doc": doc})
        message = frappe.render_template(message_html, {"doc": doc})

        frappe.sendmail(
            recipients=to or cc,
            cc=cc if to else None,
            expose_recipients="header",
            reply_to=notification_reply_to(to or cc),
            subject=subject,
            message=message,
            reference_doctype="Opportunity",
            reference_name=doc.name,
            now=True,
        )
    except Exception as e:
        frappe.log_error(
            f"Error sending closing date extended notification for {getattr(doc, 'name', '')}: {str(e)}",
            "Closing Date Extended Notification Error"
        )



def log_opportunity_notification_from_email_queue(doc, method=None):
    """Log notifications sent for Opportunities via Email Queue."""
    if not doc:
        return

    reference_doctype = getattr(doc, "reference_doctype", None)
    reference_name = getattr(doc, "reference_name", None)

    if reference_doctype != "Opportunity" or not reference_name:
        return

    recipients = getattr(doc, "recipients", None) or getattr(doc, "recipient", None) or ""
    subject = getattr(doc, "subject", None) or ""
    status = getattr(doc, "status", None) or "Queued"
    sent_at = getattr(doc, "send_after", None) or getattr(doc, "creation", None)
    message_id = getattr(doc, "message_id", None) or ""

    recipients = _normalize_recipients(recipients)
    subject = _truncate_value(subject, 140)
    status = _normalize_email_status(status)

    try:
        log = frappe.get_doc({
            "doctype": "Opportunity Notification Log",
            "opportunity": reference_name,
            "recipients": recipients,
            "subject": subject,
            "status": status,
            "email_queue": doc.name,
            "sent_at": sent_at,
            "message_id": message_id,
        })
        log.insert(ignore_permissions=True)

        update_opportunity_last_notification_fields(
            reference_name,
            recipients,
            subject,
            status,
            sent_at
        )
    except Exception as e:
        frappe.log_error(
            message=f"Error logging notification for Opportunity {reference_name}: {str(e)}",
            title="Opportunity Notification Log Error"
        )


def update_opportunity_notification_log_status(doc, method=None):
    """Update notification log status when Email Queue status changes."""
    if not doc:
        return

    reference_doctype = getattr(doc, "reference_doctype", None)
    reference_name = getattr(doc, "reference_name", None)
    if reference_doctype != "Opportunity" or not reference_name:
        return

    status = _normalize_email_status(getattr(doc, "status", None) or "Queued")
    try:
        frappe.db.set_value(
            "Opportunity Notification Log",
            {"email_queue": doc.name},
            "status",
            status,
            update_modified=False
        )
        update_opportunity_last_notification_fields(
            reference_name,
            _normalize_recipients(getattr(doc, "recipients", None) or getattr(doc, "recipient", None) or ""),
            _truncate_value(getattr(doc, "subject", None) or "", 140),
            status,
            getattr(doc, "send_after", None) or getattr(doc, "modified", None)
        )
    except Exception as e:
        frappe.log_error(
            message=f"Error updating notification log status for {doc.name}: {str(e)}",
            title="Opportunity Notification Log Status Error"
        )


def update_opportunity_last_notification_fields(opportunity_name, recipients, subject, status, sent_at):
    """Update last notification fields on Opportunity if they exist."""
    if not opportunity_name:
        return

    fields = {}
    meta = frappe.get_meta("Opportunity")

    if meta.has_field("custom_last_notification_sent"):
        fields["custom_last_notification_sent"] = sent_at
    if meta.has_field("custom_last_notification_recipients"):
        field = meta.get_field("custom_last_notification_recipients")
        fields["custom_last_notification_recipients"] = _truncate_for_field(_normalize_recipients(recipients), field)
    if meta.has_field("custom_last_notification_subject"):
        field = meta.get_field("custom_last_notification_subject")
        fields["custom_last_notification_subject"] = _truncate_for_field(subject, field)
    if meta.has_field("custom_last_notification_status"):
        field = meta.get_field("custom_last_notification_status")
        fields["custom_last_notification_status"] = _truncate_for_field(status, field)

    if fields:
        frappe.db.set_value(
            "Opportunity",
            opportunity_name,
            fields,
            update_modified=False
        )


def _normalize_email_status(status):
    if not status:
        return "Queued"

    normalized = str(status).strip()
    mapping = {
        "Not Sent": "Queued",
        "Open": "Queued",
        "Queued": "Queued",
        "Sent": "Sent",
        "Delivered": "Sent",
        "Failed": "Failed",
        "Error": "Failed"
    }
    return mapping.get(normalized, "Queued")


def _normalize_recipients(recipients):
    if recipients is None:
        return ""
    if isinstance(recipients, (list, tuple, set)):
        return ", ".join([str(r) for r in recipients if r])
    return str(recipients)


def _truncate_value(value, limit):
    if value is None:
        return ""
    text = str(value)
    if limit and len(text) > limit:
        return text[:limit]
    return text


def _truncate_for_field(value, field):
    if value is None:
        return ""
    text = str(value)

    if not field:
        return text

    if field.fieldtype == "Data":
        return _truncate_value(text, 140)
    if field.fieldtype in ("Small Text", "Text"):
        return _truncate_value(text, 1000)
    if field.fieldtype == "Select":
        return _truncate_value(text, 140)
    return text

@frappe.whitelist()
def notify_new_message(
    opportunity_name,
    tender_no,
    tender_title,
    tender_url,
    closing_date_text,
    erpnext_url,
    buyer_name,
    messages_json,
):
    """Send the 'new message on tender' email to the opportunity's responsible
    parties + their department managers. `messages_json` is a JSON string of a
    list of dicts: [{msg_id, subject, from_org, from_who, sent, body_preview}, ...].
    Called from Tender Hub when its Ariba/Maximo runner detects new messages.
    """
    import json
    from frappe.utils import escape_html

    if isinstance(messages_json, str):
        try:
            messages = json.loads(messages_json)
        except Exception:
            messages = []
    else:
        messages = messages_json or []

    if not messages:
        return {"ok": False, "reason": "no messages"}

    # To: responsible parties. Cc: their department managers + everyone with the "O&G Tender Alerts" role
    # (Tender Hub policy: that group sees every message on a tender, regardless
    # of doc.owner — particularly important for opps created via the API user).
    try:
        og_managers = _role_users("O&G Tender Alerts")
    except Exception as e:
        og_managers = []
        frappe.logger().warning(f'notify_new_message O&G role lookup failed: {e}')
    to, cc = tender_hub_to_cc(opportunity_name, og_managers)
    recipients = to + cc
    if not recipients:
        frappe.logger().warning(
            f"notify_new_message {opportunity_name}: no recipients resolved"
        )
        return {"ok": False, "reason": "no recipients"}

    # Build subject — single message uses its subject; multi-message digest
    # falls back to a count summary.
    if len(messages) == 1:
        subj = f"New message on tender {tender_no} — {messages[0].get('subject') or tender_title}"
    else:
        subj = f"{len(messages)} new messages on tender {tender_no} — {tender_title}"

    # Build the message-card HTML for each new message.
    msg_cards = []
    for m in messages:
        body_prev = escape_html((m.get("body_preview") or "")[:280])
        if not body_prev:
            body_prev = '<span style="color:#9ca3af;">[no preview available — see full thread on Tender Hub]</span>'
        else:
            body_prev = body_prev + ' <span style="color:#9ca3af;">[preview, see full thread on Tender Hub]</span>'
        msg_cards.append(f"""
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="width:100%;font-size:13px;color:#374151;margin-top:14px;">
  <tr><td style="padding:2px 12px 2px 0;color:#6b7280;width:84px;">Subject</td><td style="font-weight:600;">{escape_html(m.get('subject') or '(no subject)')}</td></tr>
  <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">From</td><td>{escape_html(m.get('from_who') or '')} {f"&middot; {escape_html(m.get('from_org'))}" if m.get('from_org') else ''}</td></tr>
  <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Sent</td><td>{escape_html(m.get('sent') or '')}</td></tr>
  <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">ID</td><td style="font-family:ui-monospace,Menlo,monospace;font-size:12px;">{escape_html(m.get('msg_id') or '')}</td></tr>
</table>
<div style="margin-top:8px;padding:12px 14px;background:#f9fafb;border-left:3px solid #0070f2;border-radius:4px;font-size:13px;color:#374151;line-height:1.55;">{body_prev}</div>
""")

    erp_link = (
        f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">ERPNext</td>'
        f'<td><a style="color:#0070f2;text-decoration:none;" href="{escape_html(erpnext_url)}">{escape_html(opportunity_name)}</a></td></tr>'
    ) if erpnext_url else ""

    html = f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#111827;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f3f4f6;padding:24px 0;">
  <tr><td align="center"><table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="background:#ffffff;border-radius:10px;overflow:hidden;">
    <tr><td style="background:#0070f2;padding:16px 24px;color:#ffffff;font-size:14px;font-weight:600;letter-spacing:0.5px;">📬 NEW MESSAGE — TENDER HUB</td></tr>
    <tr><td style="padding:24px 24px 8px;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:6px;">Tender</div>
      <div style="font-size:18px;font-weight:600;color:#111827;line-height:1.35;">{escape_html(tender_title or '')}</div>
      <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin-top:10px;font-size:13px;color:#374151;">
        <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">No.</td><td style="font-family:ui-monospace,Menlo,monospace;">{escape_html(tender_no or '')}</td></tr>
        <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Buyer</td><td>{escape_html(buyer_name or '')}</td></tr>
        <tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Closes</td><td>{escape_html(closing_date_text or '')}</td></tr>
        {erp_link}
      </table>
    </td></tr>
    <tr><td style="padding:0 24px;"><hr style="border:none;border-top:1px solid #e5e7eb;margin:16px 0 0;"></td></tr>
    <tr><td style="padding:16px 24px 8px;">
      <div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:8px;">{('Message' if len(messages) == 1 else f'{len(messages)} new messages')}</div>
      {''.join(msg_cards)}
    </td></tr>
    <tr><td align="center" style="padding:20px 24px 28px;">
      <a href="{escape_html(tender_url)}" style="display:inline-block;padding:10px 22px;background:#0070f2;color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;border-radius:6px;">View thread on Tender Hub →</a>
    </td></tr>
    <tr><td style="padding:14px 24px 18px;background:#f9fafb;font-size:12px;color:#6b7280;line-height:1.5;border-top:1px solid #e5e7eb;">
      You're receiving this because you're listed as <strong>Responsible Party</strong> on the linked ERPNext Opportunity, or as a <strong>Department Manager</strong> in Opportunity Management.<br>
      <span style="color:#9ca3af;">— ALKHORA Tender Hub · sent from <a href="https://tender.alkhora.com" style="color:#6b7280;">tender.alkhora.com</a></span>
    </td></tr>
  </table></td></tr>
</table>
</body></html>"""

    try:
        frappe.sendmail(
            recipients=to,
            cc=cc or None,
            expose_recipients="header",
            reply_to=notification_reply_to(to),
            sender=TENDER_HUB_SENDER,
            subject=subj,
            message=html,
            reference_doctype="Opportunity",
            reference_name=opportunity_name,
            now=False,
        )
        return {"ok": True, "recipients": recipients, "messages": len(messages)}
    except Exception as e:
        frappe.log_error(
            f"notify_new_message {opportunity_name} failed: {e}",
            "Tender Hub New Message Notify",
        )
        return {"ok": False, "error": str(e)[:300]}


@frappe.whitelist()
def notify_new_tenders(
    role_name,
    source_label,
    brand_color,
    header_emoji,
    audience_explainer,
    dashboard_url,
    tenders_json,
    item_noun="tender",
    extra_recipients="",
):
    """Send a 'new tender(s) available' alert to every enabled User who has
    the given role. Used by Tender Hub to fan out alerts to O&G Managers
    (PetroChina/Ariba publish) or System Managers (ITP-university publish).

    Args:
      role_name: 'O&G Manager' or 'System Manager' (or any role).
      source_label: shown in the header (e.g. 'PETROCHINA WQ1').
      brand_color: hex string, e.g. '#b8362e'.
      header_emoji: '🆕' or '🎓'.
      audience_explainer: footer line — 'you have the X role in ERPNext'.
      dashboard_url: where the bottom CTA jumps to.
      tenders_json: JSON string, list of dicts: {number, title, buyer,
                    parent, published, closes, type, tender_url, source_url,
                    pdf_url}. parent/published/type/source_url/pdf_url are
                    all optional.
    """
    import json
    from frappe.utils import escape_html

    if isinstance(tenders_json, str):
        try:
            tenders = json.loads(tenders_json)
        except Exception:
            tenders = []
    else:
        tenders = tenders_json or []
    if not tenders:
        return {"ok": False, "reason": "no tenders"}

    # Recipient query: enabled users with this role.
    recipients = frappe.db.sql_list("""
        SELECT DISTINCT u.name
        FROM `tabUser` u
        INNER JOIN `tabHas Role` hr
                ON hr.parent = u.name AND hr.parenttype = 'User'
        WHERE u.enabled = 1
          AND hr.role = %(role)s
          AND u.name NOT IN ('Guest', 'Administrator')
    """, {"role": role_name})
    recipients = [r for r in (recipients or []) if r]

    # Union in any per-buyer extra recipients (e.g. account-specific alerts
    # that Tender Hub wants routed to a single person on top of the role fan-out).
    extras = extra_recipients
    if isinstance(extras, str) and extras.strip():
        try:
            extras = json.loads(extras)
        except Exception:
            extras = [e.strip() for e in extras.split(",") if e.strip()]
    if isinstance(extras, list):
        for e in extras:
            if e and e not in recipients:
                recipients.append(e)

    if not recipients:
        frappe.logger().warning(
            f"notify_new_tenders: no recipients (role={role_name!r}, extras={extras})"
        )
        return {"ok": False, "reason": f"no recipients (role={role_name})"}

    color = brand_color or "#0070f2"
    is_digest = len(tenders) >= 2
    noun = (item_noun or "tender").strip() or "tender"
    noun_plur = noun + "s"

    if is_digest:
        subj = f"{header_emoji} {len(tenders)} new {noun_plur} from {source_label}"
    else:
        t = tenders[0]
        subj = f"{header_emoji} New {noun} — {t.get('number') or ''} — {(t.get('title') or '')[:80]}"

    def _render_single(t):
        rows = []
        rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;width:84px;">No.</td><td style="font-family:ui-monospace,Menlo,monospace;">{escape_html(t.get("number") or "")}</td></tr>')
        buyer = (t.get("buyer") or "")
        if t.get("parent"):
            buyer += f' · {t.get("parent")}'
        rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Buyer</td><td>{escape_html(buyer)}</td></tr>')
        if t.get("published"):
            rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Published</td><td>{escape_html(t.get("published") or "")}</td></tr>')
        if t.get("closes"):
            rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Closes</td><td>{escape_html(t.get("closes") or "")}</td></tr>')
        if t.get("type"):
            rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Type</td><td>{escape_html(t.get("type") or "")}</td></tr>')
        if t.get("sector"):
            rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Sector</td><td>{escape_html(t.get("sector") or "")}</td></tr>')
        if t.get("cost"):
            rows.append(f'<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Est. cost</td><td style="font-weight:600;">{escape_html(t.get("cost") or "")}</td></tr>')
        cta = f'<a href="{escape_html(t.get("tender_url") or dashboard_url)}" style="display:inline-block;padding:10px 22px;background:{color};color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;border-radius:6px;">View on Tender Hub →</a>'
        if t.get("source_url"):
            cta += f'<a href="{escape_html(t.get("source_url"))}" style="display:inline-block;margin-left:8px;padding:10px 18px;border:1px solid #d1d5db;color:#374151;text-decoration:none;font-weight:500;font-size:14px;border-radius:6px;">Open in source ↗</a>'
        if t.get("pdf_url"):
            cta += f'<a href="{escape_html(t.get("pdf_url"))}" style="display:inline-block;margin-left:8px;padding:10px 18px;border:1px solid #d1d5db;color:#374151;text-decoration:none;font-weight:500;font-size:14px;border-radius:6px;">📄 Download PDF</a>'
        return f"""
<tr><td style="padding:24px 24px 8px;">
  <div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:6px;">{noun.title()}</div>
  <div style="font-size:18px;font-weight:600;color:#111827;line-height:1.35;">{escape_html(t.get('title') or '')}</div>
  <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin-top:10px;font-size:13px;color:#374151;">
    {''.join(rows)}
  </table>
</td></tr>
<tr><td align="center" style="padding:20px 24px 28px;">{cta}</td></tr>"""

    def _render_card(t):
        sub = (t.get("buyer") or "")
        if t.get("parent"):
            sub = f'{escape_html(t.get("parent"))} &nbsp;·&nbsp; {escape_html(t.get("buyer") or "")}'
        else:
            sub = escape_html(sub)
        rtl = ' dir="rtl"' if any(c in (t.get("title") or "") for c in "آأإابتثجحخدذرزسشصضطظعغفقكلمنهويةى") else ""
        meta = f'{escape_html(t.get("number") or "")}' + (f' &nbsp;·&nbsp; closes {escape_html(t.get("closes"))}' if t.get("closes") else '')
        if t.get("sector"):
            meta += f' &nbsp;·&nbsp; {escape_html(t.get("sector"))}'
        if t.get("cost"):
            meta += f' &nbsp;·&nbsp; <span style="font-weight:600;color:#111827;">{escape_html(t.get("cost"))}</span>'
        actions = f'<a href="{escape_html(t.get("tender_url") or dashboard_url)}" style="display:inline-block;padding:6px 14px;background:{color};color:#ffffff;text-decoration:none;font-weight:500;font-size:12px;border-radius:5px;">View →</a>'
        if t.get("pdf_url"):
            actions += f'<a href="{escape_html(t.get("pdf_url"))}" style="display:inline-block;margin-left:6px;padding:6px 14px;border:1px solid #d1d5db;color:#374151;text-decoration:none;font-weight:500;font-size:12px;border-radius:5px;">📄 PDF</a>'
        return f"""
<tr><td style="padding:14px 24px 0;">
  <div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:6px;"{rtl}>{sub}</div>
  <div style="font-size:15px;font-weight:600;color:#111827;line-height:1.35;"{rtl}>{escape_html(t.get('title') or '')}</div>
  <div style="margin-top:4px;font-size:12px;color:#6b7280;font-family:ui-monospace,Menlo,monospace;">{meta}</div>
  <div style="margin-top:8px;">{actions}</div>
</td></tr>
<tr><td style="padding:0 24px;"><hr style="border:none;border-top:1px solid #e5e7eb;margin:14px 0;"></td></tr>"""

    if is_digest:
        body_blocks = "".join(_render_card(t) for t in tenders[:25])
        # remove trailing hr
        body_blocks = body_blocks.rstrip()
        if body_blocks.endswith("<hr></td></tr>"):
            body_blocks = body_blocks
        bottom_cta = f'<tr><td align="center" style="padding:8px 24px 22px;"><a href="{escape_html(dashboard_url)}" style="display:inline-block;padding:10px 22px;background:{color};color:#ffffff;text-decoration:none;font-weight:600;font-size:14px;border-radius:6px;">Open dashboard →</a></td></tr>'
        body_html = body_blocks + bottom_cta
    else:
        body_html = _render_single(tenders[0])

    html = f"""<!DOCTYPE html>
<html><body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#111827;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f3f4f6;padding:24px 0;">
  <tr><td align="center"><table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="background:#ffffff;border-radius:10px;overflow:hidden;">
    <tr><td style="background:{color};padding:16px 24px;color:#ffffff;font-size:14px;font-weight:600;letter-spacing:0.5px;">{header_emoji} {(('NEW ' + noun.upper()) if not is_digest else f'{len(tenders)} NEW ' + noun_plur.upper())} — {escape_html(source_label).upper()}</td></tr>
    {body_html}
    <tr><td style="padding:14px 24px 18px;background:#f9fafb;font-size:12px;color:#6b7280;line-height:1.5;border-top:1px solid #e5e7eb;">
      You're receiving this because {audience_explainer}<br>
      <span style="color:#9ca3af;">— ALKHORA Tender Hub · sent from <a href="https://tender.alkhora.com" style="color:#6b7280;">tender.alkhora.com</a></span>
    </td></tr>
  </table></td></tr>
</table>
</body></html>"""

    try:
        frappe.sendmail(
            recipients=recipients,
            expose_recipients="header",   # one email everyone sees addressed, not a copy each
            sender=TENDER_HUB_SENDER,
            subject=subj,
            message=html,
            now=False,
        )
        return {"ok": True, "recipients": recipients, "tenders": len(tenders)}
    except Exception as e:
        frappe.log_error(
            f"notify_new_tenders ({role_name}, {source_label}) failed: {e}",
            "Tender Hub New Tender Notify",
        )
        return {"ok": False, "error": str(e)[:300]}


# ---------------------------------------------------------------------------
# Strip undeliverable recipients (e.g. *.local placeholder addresses) before
# the SMTP server gets them — otherwise a single bad address fails the whole
# batch with SMTPRecipientsRefused and clogs the queue.
# ---------------------------------------------------------------------------
import re

_INVALID_TLDS = (".local", ".invalid", ".test", ".example")

# Hard blocklist — bot/review accounts that should never receive notifications.
# Add or remove addresses here as needed (lowercase). The filter runs before
# every Email Queue insert, so changes take effect on the next email.
_EMAIL_BLOCKLIST = {
    "admin-erp@alkhora.com",
    "applereview@alkhora.com",
    "tender-bot@alkhora.com",
    "apple@alkhora.com",
    "googlereview@alkhora.com",
}


_NO_NOTIFICATION_ROLES = {"ESS Reviewer", "Bot Account"}


@frappe.whitelist(allow_guest=True)
def _user_has_no_notify_role(email: str) -> bool:
    """True if this user holds any role flagged as 'no notifications' (ESS Reviewer, Bot Account)."""
    if not email or "@" not in email:
        return False
    if not frappe.db.exists("User", email):
        return False
    try:
        roles = {r.role for r in frappe.get_all(
            "Has Role", filters={"parent": email}, fields=["role"]
        )}
        return bool(roles & _NO_NOTIFICATION_ROLES)
    except Exception:
        return False


def _is_invalid_email(addr: str) -> bool:
	if not addr or "@" not in addr:
		return True
	addr = addr.strip().lower()
	if addr in _EMAIL_BLOCKLIST:
		return True
	# Role-based exclusion: review accounts (Apple/Google) and bot accounts never get emails.
	if _user_has_no_notify_role(addr):
		return True
	domain = addr.split("@", 1)[1]
	# Drop accounts that can't actually receive mail
	return any(domain.endswith(tld) for tld in _INVALID_TLDS) or domain in ("localhost", "")




def _strip_addrs_from_to_header(message, blocked_addrs):
    """Remove specific email addresses from the visible 'To:' header in a MIME message."""
    import re
    blocked_lower = {a.lower() for a in blocked_addrs}

    def _replace(match):
        addrs_part = match.group(1)
        addrs = [a.strip() for a in addrs_part.split(",")]
        kept = []
        for a in addrs:
            email_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", a)
            if email_m and email_m.group(0).lower() in blocked_lower:
                continue
            if a:
                kept.append(a)
        return "To: " + ", ".join(kept) if kept else "To: undisclosed-recipients:;"

    # Match "To: ..." header (handles multi-line folding via leading whitespace)
    return re.sub(
        r"^To:\s*([^\r\n]+(?:\r?\n[ \t]+[^\r\n]+)*)",
        _replace,
        message,
        count=1,
        flags=re.MULTILINE,
    )


def _set_reply_to_header(message, value):
    """Replace the Reply-To header in a MIME message, or add one after From."""
    import re

    if re.search(r"^Reply-To:", message, flags=re.MULTILINE):
        return re.sub(
            r"^Reply-To:\s*([^\r\n]+(?:\r?\n[ \t]+[^\r\n]+)*)",
            lambda _m: "Reply-To: " + value,
            message,
            count=1,
            flags=re.MULTILINE,
        )
    return re.sub(
        r"^(From:\s*[^\r\n]+(?:\r?\n[ \t]+[^\r\n]+)*)",
        lambda m: m.group(1) + "\nReply-To: " + value,
        message,
        count=1,
        flags=re.MULTILINE,
    )


def _addresses_in_header(message, header):
    """The bare email addresses listed in one MIME header."""
    import re

    m = re.search(
        r"^%s:\s*([^\r\n]+(?:\r?\n[ \t]+[^\r\n]+)*)" % header,
        message,
        flags=re.MULTILINE,
    )
    if not m:
        return []
    return re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", m.group(1))


def redirect_reply_to(doc, method=None):
    """Email Queue before_insert — point Reply-To at people, not at the robot.

    Frappe falls back to `reply_to or sender`, and its Notification sender never passes
    reply_to, so a reply to any notification lands in the unattended ERP mailbox. Here
    the header is pointed at whoever is in To instead, so Reply and Reply-All reach the
    responsible parties and erp@alkhora.com appears only in From.

    Silent on any failure: a header we could not rewrite must never stop the email.
    """
    try:
        message = getattr(doc, "message", None)
        if not message:
            return

        current = _addresses_in_header(message, "Reply-To")
        mailbox = NOTIFICATION_MAILBOX.lower()
        # Only touch it where it still points at the unattended mailbox. A sender that
        # set its own Reply-To deliberately is left alone.
        if current and not all(a.lower() == mailbox for a in current):
            return

        targets = [a for a in _addresses_in_header(message, "To")
                   if a.lower() != mailbox]
        if not targets:
            return

        doc.message = _set_reply_to_header(message, ", ".join(targets))
    except Exception as exc:  # noqa: BLE001
        frappe.logger().warning(
            "reply-to rewrite failed for %s: %s" % (getattr(doc, "name", "(new)"), exc)
        )


def filter_invalid_email_recipients(doc, method=None):
    """Email Queue before_insert hook — remove undeliverable recipients
    AND strip them from the visible 'To:' header so other recipients don't
    see internal/bot addresses."""
    import frappe
    if not getattr(doc, "recipients", None):
        return
    keep = []
    dropped = []
    for r in doc.recipients:
        if _is_invalid_email(r.recipient):
            dropped.append(r.recipient)
        else:
            keep.append(r)
    if not dropped:
        return
    doc.recipients = keep
    if not keep:
        doc.status = "Cancelled"
        doc.error = (doc.error or "") + f"\nAll recipients filtered as undeliverable: {', '.join(dropped)}"
    else:
        # Also strip from the visible "To:" header
        if getattr(doc, "message", None):
            try:
                doc.message = _strip_addrs_from_to_header(doc.message, dropped)
            except Exception as e:
                frappe.logger().warning(f"to-header rewrite failed for {doc.name or '(new)'}: {e}")
        frappe.logger().info(
            f"Email Queue {doc.name or '(new)'}: dropped {len(dropped)} undeliverable recipient(s): {dropped}"
        )


@frappe.whitelist()
def notify_buyer_message_digest(
    role_name,
    source_label,
    brand_color,
    header_emoji,
    audience_explainer,
    dashboard_url,
    tenders_json,
    max_total_attachment_bytes=15 * 1024 * 1024,
    opportunity_name=None,
):
    """Send a digest email of buyer clarification messages to every enabled
    User with `role_name`. Groups multiple tenders' messages into ONE email.

    With `opportunity_name` (one tender, linked to an ERPNext Opportunity) the
    email also goes to that Opportunity's responsible parties and their
    department managers, is filed against the Opportunity (Opportunity
    Notification Log), and each message is posted as a Comment on it so the
    thread lives in ERPNext, not only in inboxes.
    Full message body is rendered (escaped, so buyers can't inject markup).
    Attachments are inlined via frappe.sendmail's `attachments` argument;
    total is capped (default 15MB) — overflow files still show in the
    'Attachments' section (labeled as fetch-from-Tender-Hub).

    `tenders_json` (string OR list):
      [
        {
          "tender_no", "tender_title", "tender_url", "buyer", "closes",
          "messages": [
            {"sender", "subject", "sent", "body_text",
             "attachments": [{"filename", "content_base64"}, ...]}
          ]
        }, ...
      ]
    """
    import json
    import base64
    from frappe.utils import escape_html

    if isinstance(tenders_json, str):
        try:
            tenders = json.loads(tenders_json)
        except Exception:
            tenders = []
    else:
        tenders = tenders_json or []
    if not tenders:
        return {"ok": False, "reason": "no tenders"}
    total_messages = sum(len(t.get("messages") or []) for t in tenders)
    if not total_messages:
        return {"ok": False, "reason": "no messages"}

    if opportunity_name and not frappe.db.exists("Opportunity", opportunity_name):
        opportunity_name = None

    to, cc = tender_hub_to_cc(opportunity_name, _role_users(role_name))
    recipients = to + cc
    if not recipients:
        frappe.logger().warning(
            f"notify_buyer_message_digest: no recipients (role {role_name!r}, opportunity {opportunity_name!r})"
        )
        return {"ok": False, "reason": "no recipients"}

    color = brand_color or "#0070f2"

    if total_messages == 1 and len(tenders) == 1:
        t = tenders[0]
        m = (t.get("messages") or [{}])[0]
        subj = f"{header_emoji} New message on {t.get('tender_no') or ''} — {m.get('subject') or t.get('tender_title') or ''}"[:200]
    else:
        subj = f"{header_emoji} {total_messages} new messages from {source_label}"

    email_attachments = []
    total_bytes = 0
    try:
        cap = int(max_total_attachment_bytes)
    except Exception:
        cap = 15 * 1024 * 1024
    for t in tenders:
        for m in (t.get("messages") or []):
            for a in (m.get("attachments") or []):
                b64 = a.get("content_base64") or ""
                if not b64:
                    a["included_in_email"] = False
                    continue
                try:
                    raw = base64.b64decode(b64)
                except Exception:
                    a["included_in_email"] = False
                    continue
                if total_bytes + len(raw) > cap:
                    a["included_in_email"] = False
                    continue
                total_bytes += len(raw)
                email_attachments.append({"fname": a.get("filename") or "attachment", "fcontent": raw})
                a["included_in_email"] = True
                a["size_bytes"] = len(raw)

    docs_link = _nextcloud_docs_link(opportunity_name)

    def _render_message(m):
        subject = escape_html(m.get("subject") or "(no subject)")
        sender = escape_html(m.get("sender") or "buyer")
        sent = escape_html(m.get("sent") or "")
        body = (m.get("body_text") or "").strip()
        body_html_part = escape_html(body).replace("\n", "<br>") if body else '<span style="color:#9ca3af;">[no body captured]</span>'
        rtl = ' dir="rtl"' if any(c in body for c in "آأإابتثجحخدذرزسشصضطظعغفقكلمنهويةى") else ""
        atts = m.get("attachments") or []
        att_html = ""
        if atts:
            items = []
            for a in atts:
                fn = escape_html(a.get("filename") or "attachment")
                if a.get("included_in_email") is True:
                    size_kb = int((a.get("size_bytes") or 0) / 1024) or 1
                    items.append('<li>📎 <span style="font-weight:500;">' + fn + '</span> <span style="color:#9ca3af;font-size:11px;">· ' + str(size_kb) + ' KB · attached to this email</span></li>')
                elif docs_link or _erp_file_link(opportunity_name, a):
                    # Too big for email: the same file is on the Opportunity (Tender Hub attaches it before
                    # sending) and so in Nextcloud (Ahmed, 2026-12-17). First a PUBLIC Nextcloud link - it
                    # opens for anyone, while the folder is shared only with the "Oil & Gas" group and Aya
                    # Jaber and Abdulrahman have no Nextcloud account. ERPNext's copy is the fallback: every
                    # recipient is an ERPNext user picked from the Opportunity.
                    size = a.get("size_bytes") or 0
                    size_txt = (" · %.1f MB" % (size / 1048576)) if size else ""
                    nc_name = a.get("nextcloud_name") or a.get("filename") or "attachment"
                    pub = _public_file_link(opportunity_name, a)
                    erp_link = _erp_file_link(opportunity_name, a)
                    links = []
                    if pub:
                        until = frappe.utils.formatdate(pub.get("expires"), "dd/MM/yyyy") if pub.get("expires") else ""
                        links.append('<a href="' + escape_html(pub.get("download_url") or pub.get("url"))
                                     + '" style="color:#0070f2;font-size:12px;font-weight:600;">Download</a>'
                                     + (' <span style="color:#9ca3af;font-size:11px;">(link works until ' + until + ')</span>' if until else ''))
                    if erp_link:
                        links.append('<a href="' + escape_html(erp_link) + '" style="color:#0070f2;font-size:12px;'
                                     + ('' if pub else 'font-weight:600;') + '">' + ('ERPNext copy' if pub else 'Download from ERPNext') + '</a>')
                    if docs_link and not pub:
                        links.append('<a href="' + escape_html(docs_link) + '" style="color:#0070f2;font-size:12px;">Open the Nextcloud folder</a>')
                    items.append('<li>📎 <span style="font-weight:500;">' + fn + '</span> <span style="color:#9ca3af;font-size:11px;">'
                                 + size_txt + ' · too big to email</span><br>' + ' · '.join(links)
                                 + ('' if pub else ' <span style="color:#9ca3af;font-size:11px;">as “' + escape_html(nc_name) + '”</span>') + '</li>')
                else:
                    items.append('<li>📎 <span style="font-weight:500;">' + fn + '</span> <span style="color:#9ca3af;font-size:11px;">· fetch from Tender Hub (not attached)</span></li>')
            att_html = ('<div style="margin-top:10px;font-size:12px;color:#374151;">'
                        '<div style="color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:4px;font-size:11px;">Attachments (' + str(len(atts)) + ')</div>'
                        '<ul style="margin:0;padding-left:18px;">' + "".join(items) + '</ul></div>')
        card = (
            '<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="width:100%;font-size:13px;color:#374151;margin-top:14px;">'
            '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;width:84px;">Subject</td><td style="font-weight:600;">' + subject + '</td></tr>'
            '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">From</td><td>' + sender + '</td></tr>'
            '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Sent</td><td>' + sent + '</td></tr>'
            '</table>'
            '<div' + rtl + ' style="margin-top:8px;padding:12px 14px;background:#f9fafb;border-left:3px solid ' + color + ';border-radius:4px;font-size:13px;color:#374151;line-height:1.55;">'
            + body_html_part + '</div>' + att_html
        )
        return card

    def _render_tender(t):
        rows = '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">No.</td><td style="font-family:ui-monospace,Menlo,monospace;">' + escape_html(t.get("tender_no") or "") + '</td></tr>'
        if t.get("buyer"):
            rows += '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Buyer</td><td>' + escape_html(t.get("buyer")) + '</td></tr>'
        if t.get("closes"):
            rows += '<tr><td style="padding:2px 12px 2px 0;color:#6b7280;">Closes</td><td>' + escape_html(t.get("closes")) + '</td></tr>'
        msgs = t.get("messages") or []
        msg_cards = "".join(_render_message(m) for m in msgs)
        cta_href = escape_html(t.get("tender_url") or dashboard_url)
        cta = '<a href="' + cta_href + '" style="display:inline-block;margin-top:14px;padding:8px 18px;background:' + color + ';color:#ffffff;text-decoration:none;font-weight:600;font-size:13px;border-radius:6px;">View thread on Tender Hub →</a>'
        return (
            '<tr><td style="padding:22px 24px 8px;border-top:1px solid #e5e7eb;">'
            '<div style="font-size:12px;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:6px;">Tender</div>'
            '<div style="font-size:16px;font-weight:600;color:#111827;line-height:1.35;">' + escape_html(t.get("tender_title") or "") + '</div>'
            '<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin-top:8px;font-size:13px;color:#374151;">' + rows + '</table>'
            + msg_cards + cta + '</td></tr>'
        )

    tender_blocks = "".join(_render_tender(t) for t in tenders)
    noun = "MESSAGE" if total_messages == 1 else "MESSAGES"
    html = (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#111827;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f3f4f6;padding:24px 0;">'
        '<tr><td align="center"><table role="presentation" width="640" cellspacing="0" cellpadding="0" border="0" style="background:#ffffff;border-radius:10px;overflow:hidden;">'
        '<tr><td style="background:' + color + ';padding:16px 24px;color:#ffffff;font-size:14px;font-weight:600;letter-spacing:0.5px;">'
        + header_emoji + ' ' + str(total_messages) + ' NEW ' + noun + ' — ' + escape_html(source_label).upper() + '</td></tr>'
        + tender_blocks +
        '<tr><td align="center" style="padding:12px 24px 24px;">'
        '<a href="' + escape_html(dashboard_url) + '" style="display:inline-block;padding:9px 20px;background:#ffffff;color:' + color + ';border:1px solid ' + color + ';text-decoration:none;font-weight:500;font-size:13px;border-radius:6px;">Open dashboard →</a>'
        '</td></tr>'
        '<tr><td style="padding:14px 24px 18px;background:#f9fafb;font-size:12px;color:#6b7280;line-height:1.5;border-top:1px solid #e5e7eb;">'
        "You&#39;re receiving this because " + audience_explainer + '<br>'
        '<span style="color:#9ca3af;">— ALKHORA Tender Hub · sent from <a href="https://tender.alkhora.com" style="color:#6b7280;">tender.alkhora.com</a></span>'
        '</td></tr></table></td></tr></table></body></html>'
    )
    sendmail_kwargs = dict(recipients=to, cc=cc or None, expose_recipients="header",
                           reply_to=notification_reply_to(to) if opportunity_name else None,
                           sender=TENDER_HUB_SENDER, subject=subj, message=html, now=False)
    if email_attachments:
        sendmail_kwargs["attachments"] = email_attachments
    if opportunity_name:
        sendmail_kwargs["reference_doctype"] = "Opportunity"
        sendmail_kwargs["reference_name"] = opportunity_name
        _comment_messages_on_opportunity(opportunity_name, source_label, tenders)
    try:
        frappe.sendmail(**sendmail_kwargs)
        return {
            "ok": True, "recipients": recipients,
            "tenders": len(tenders), "messages": total_messages,
            "attachments_bytes": total_bytes,
        }
    except Exception as e:
        frappe.log_error(
            f"notify_buyer_message_digest ({role_name}, {source_label}) failed: {e}",
            "Tender Hub Buyer Message Digest",
        )
        return {"ok": False, "error": str(e)[:300]}


def _comment_messages_on_opportunity(opportunity_name, source_label, tenders):
    """Post each portal message as a Comment on the Opportunity's timeline.
    Best effort: a failed comment must never block the email."""
    from frappe.utils import escape_html

    for t in tenders:
        for m in (t.get("messages") or []):
            body = (m.get("body_text") or "").strip()
            files = [a.get("filename") for a in (m.get("attachments") or []) if a.get("filename")]
            content = (
                "<p><b>" + escape_html(source_label or "Portal") + " message</b> from "
                + escape_html(m.get("sender") or "buyer") + " · " + escape_html(m.get("sent") or "") + "</p>"
                + ("<p>" + escape_html(body).replace("\n", "<br>") + "</p>" if body else "")
                + ("<p>Attachments: " + escape_html(", ".join(files)) + "</p>" if files else "")
            )
            try:
                frappe.get_doc({
                    "doctype": "Comment",
                    "comment_type": "Comment",
                    "reference_doctype": "Opportunity",
                    "reference_name": opportunity_name,
                    "comment_email": "tender-bot@alkhora.com",
                    "comment_by": "Tender Hub",
                    "content": content,
                }).insert(ignore_permissions=True)
            except Exception as e:
                frappe.log_error(
                    f"Tender Hub comment on {opportunity_name} failed: {e}",
                    "Tender Hub Buyer Message Digest",
                )


# ---------------------------------------------------------------------------
# Cascade-delete Opportunity Notification Log rows when the Opportunity is
# trashed (on_trash) or cancelled (on_cancel). Prevents "linked with
# Opportunity Notification Log …" errors that block deletion/cancellation.
# ---------------------------------------------------------------------------

def delete_related_notification_logs(doc, method=None):
    """Delete all Opportunity Notification Log rows that reference this Opportunity."""
    import frappe
    log_names = frappe.get_all(
        "Opportunity Notification Log",
        filters={"opportunity": doc.name},
        pluck="name",
    )
    for name in log_names:
        try:
            frappe.delete_doc(
                "Opportunity Notification Log", name,
                ignore_permissions=True, force=True, delete_permanently=True,
            )
        except Exception:
            frappe.log_error(
                title="Cascade delete of Opportunity Notification Log failed",
                message=f"opp={doc.name} log={name}",
            )
