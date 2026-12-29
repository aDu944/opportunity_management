"""The employee's device token, read marks, and the staff directory.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe import _


@frappe.whitelist()
def get_my_fcm_token():
    """Return the FCM token currently stored for the logged-in user."""
    user = frappe.session.user
    employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if not employee:
        return {"token": None}
    token = frappe.db.get_value("Employee", employee, "custom_fcm_token")
    return {"token": token}


@frappe.whitelist()
def get_employee_directory(search=None, branch=None, department=None, limit=200):
    """Return a lightweight, searchable list of active employees for the
    mobile Employee Directory feature.

    Only exposes non-sensitive fields (name, designation, department, branch,
    cell number, company email, image). No salary / DOB / personal_email /
    home address.

    Filters (all optional):
      search     — case-insensitive substring match against name/designation/department/cell/email
      branch     — exact branch match
      department — exact department match
      limit      — cap the result count (default 200; hard max 1000)
    """
    limit = min(int(limit or 200), 1000)

    # App-store review accounts ('Apple Review', 'Apple Reviewer',
    # 'Google Review', 'Apple Reveiew' typo, etc.) are provisioned as
    # Employees so the reviewer can sign in, but they must never appear
    # in the real Employee Directory. Substring match on {brand} + review
    # so future spelling variants ('Reviewer', 'Reveiewer'…) stay
    # excluded without another patch.
    # NOTE the doubled %% in the literal LIKE patterns — this SQL is
    # passed through pymysql's parameter interpolation later, and a bare
    # % gets consumed by the format machinery, which then throws
    # "TypeError: not enough arguments for format string" when the
    # values dict doesn't provide matching keys.
    conditions = [
        "e.status = 'Active'",
        "LOWER(e.employee_name) NOT LIKE '%%apple%%review%%'",
        "LOWER(e.employee_name) NOT LIKE '%%google%%review%%'",
    ]
    values = {}
    if branch:
        conditions.append("e.branch = %(branch)s")
        values["branch"] = branch
    if department:
        conditions.append("e.department = %(department)s")
        values["department"] = department
    if search:
        conditions.append(
            "(e.employee_name LIKE %(q)s OR e.designation LIKE %(q)s OR "
            "e.department LIKE %(q)s OR e.cell_number LIKE %(q)s OR "
            "e.company_email LIKE %(q)s OR e.name LIKE %(q)s)"
        )
        values["q"] = f"%{search}%"

    rows = frappe.db.sql(
        f"""
        SELECT
          e.name,
          e.employee_name,
          e.designation,
          e.department,
          e.branch,
          e.cell_number,
          e.company_email,
          e.image,
          e.user_id
        FROM `tabEmployee` e
        WHERE {' AND '.join(conditions)}
        ORDER BY e.employee_name
        LIMIT {limit}
        """,
        values,
        as_dict=True,
    )
    return rows


@frappe.whitelist()
def register_fcm_token(token, app_version=None, platform=None):
    """Store the FCM token on the Employee record for the logged-in user.
    Also records the reported app version + platform so HR can target
    re-login pushes / migration notices to specific older clients.

    If a different token is already stored (another device), sends a
    force_logout FCM message to that device before replacing the token.
    """
    try:
        from opportunity_management.opportunity_management.fcm_utils import send_fcm
        user = frappe.session.user
        employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
        if not employee:
            return {"status": "no_employee", "user": user}

        old_token = frappe.db.get_value("Employee", employee, "custom_fcm_token")
        if old_token and old_token != token:
            send_fcm(old_token, title="Session Ended", body="You have been logged in on another device.",
                     data={"type": "force_logout"})

        # Normalise the version string ("1.0.8+15" → "1.0.8+15"; truncate).
        ver = (str(app_version) if app_version else "").strip()[:20] or None
        plat = (str(platform) if platform else "").strip()
        if plat not in ("iOS", "Android"):
            plat = None

        frappe.db.sql(
            """
            UPDATE `tabEmployee`
            SET `custom_fcm_token` = %s,
                `custom_app_version` = COALESCE(%s, `custom_app_version`),
                `custom_app_version_updated` = NOW(),
                `custom_app_platform` = COALESCE(%s, `custom_app_platform`)
            WHERE `name` = %s
            """,
            (token, ver, plat, employee),
        )
        frappe.db.commit()
        return {"status": "ok", "employee": employee,
                "app_version": ver, "platform": plat}
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "register_fcm_token error")
        frappe.throw(str(e))


@frappe.whitelist()
def mark_notifications_as_read():
    """Mark all Notification Log entries for the current user as read."""
    frappe.db.sql("""
        UPDATE `tabNotification Log`
        SET `read` = 1
        WHERE `for_user` = %s AND `read` = 0
    """, frappe.session.user)
    frappe.db.commit()
    return {"status": "ok"}


@frappe.whitelist(methods=["POST"])
def delete_notification(name):
    """Delete one of the current user's own notifications.

    Staff only have read access to Notification Log, so the app cannot use
    /api/resource. Someone else's row is left alone, not reported.
    """
    frappe.db.delete("Notification Log", {"name": str(name), "for_user": frappe.session.user})
    return {"status": "ok"}


# ── my own Employee record ───────────────────────────────────────────────────
# Only the "Employee Self Service" and HR roles may write Employee, and a third
# of the staff have neither, so /api/resource/Employee refused their changes.

PHOTO_TYPES = {"jpg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024


def _my_employee():
    name = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
    if not name:
        frappe.throw(_("No employee record is linked to your account"))
    return frappe.get_doc("Employee", name)


@frappe.whitelist(methods=["POST"])
def update_my_profile(cell_number=None, personal_email=None, gender=None, blood_group=None, date_of_birth=None):
    """Save the profile fields the app lets people edit, on their own record.
    A field that is not sent is left alone; an empty one is cleared."""
    sent = {"cell_number": cell_number, "personal_email": personal_email, "gender": gender,
            "blood_group": blood_group, "date_of_birth": date_of_birth}
    employee = _my_employee()
    for field, value in sent.items():
        if value is not None:
            employee.set(field, str(value).strip() or None)
    employee.save(ignore_permissions=True)
    return {"status": "ok"}


def photo_extension(content):
    """"jpg" / "png" from the bytes themselves, else None."""
    return next((ext for ext, magic in PHOTO_TYPES.items() if (content or b"").startswith(magic)), None)


@frappe.whitelist(methods=["POST"])
def set_my_photo():
    """Replace the caller's own photo with the uploaded `file`."""
    employee = _my_employee()
    upload = frappe.request.files.get("file") if frappe.request else None
    content = upload.stream.read(MAX_PHOTO_BYTES + 1) if upload else b""
    extension = photo_extension(content)
    if not extension:
        frappe.throw(_("Choose a JPG or PNG photo"))
    if len(content) > MAX_PHOTO_BYTES:
        frappe.throw(_("The photo is too large"))
    photo = frappe.get_doc({
        "doctype": "File", "file_name": "{0}-photo.{1}".format(employee.name, extension),
        "attached_to_doctype": "Employee", "attached_to_name": employee.name,
        "attached_to_field": "image", "is_private": 0, "content": content,
    }).save(ignore_permissions=True)
    employee.image = photo.file_url
    employee.save(ignore_permissions=True)
    return {"file_url": photo.file_url}
